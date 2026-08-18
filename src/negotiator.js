import { getLLMClient, getModel } from "./llm.js";

function parseISO(slot) {
    const d = new Date(slot);
    if (isNaN(d.getTime())) return null;
    return d;
}

function formatTime(d) {
    return d.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit", timeZoneName: "short" });
}

function formatDate(d) {
    return d.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", year: "numeric" });
}

export function findOverlappingSlots(avail1, avail2, durationMinutes) {
    const sorted1 = avail1.map(a => parseISO(a)).filter(Boolean).sort((a, b) => a - b);
    const sorted2 = avail2.map(a => parseISO(a)).filter(Boolean).sort((a, b) => a - b);

    const overlaps = [];
    const durationMs = durationMinutes * 60 * 1000;

    for (const slot1 of sorted1) {
        for (const slot2 of sorted2) {
            const start = new Date(Math.max(slot1.getTime(), slot2.getTime()));
            const endCandidate = new Date(Math.min(
                slot1.getTime() + durationMs,
                slot2.getTime() + durationMs
            ));
            if (endCandidate.getTime() - start.getTime() >= durationMs) {
                overlaps.push(start.toISOString().replace(/\.000Z$/, "Z"));
            }
        }
    }

    return [...new Set(overlaps)].sort();
}

const SYSTEM_PROMPT = `You are an intelligent calendar negotiation assistant. Given participants' availability and preferences, suggest optimal meeting times.

Analyze:
1. Overlapping availability windows
2. Time zone differences
3. Participant preferences (morning vs afternoon, specific days)
4. Meeting urgency and duration
5. Fairness — distribute inconvenience evenly

Return a JSON object with EXACTLY these fields:
{
  "recommendedTime": "<ISO 8601 datetime of best slot>",
  "alternatives": ["<ISO 8601 datetime>", ...],
  "reasoning": "<why this time was chosen>",
  "timeZoneSuggestions": ["<timezone consideration note>", ...],
  "confidence": <number 0.0-1.0>,
  "negotiationNotes": "<any notes about trade-offs made>"
}`;

export async function suggestMeetingTime(args) {
    const { participantAvailabilities, durationMinutes, title, preferredDays, preferredTimeOfDay, meetingUrgency } = args;

    const allSlots = participantAvailabilities.map(p => ({
        name: p.name || "Participant",
        slots: p.slots || []
    }));

    if (allSlots.length < 2) {
        throw new Error("At least 2 participants are required for scheduling");
    }

    let commonSlots = findOverlappingSlots(allSlots[0].slots, allSlots[1].slots, durationMinutes);
    for (let i = 2; i < allSlots.length && commonSlots.length > 0; i++) {
        const next = findOverlappingSlots(commonSlots, allSlots[i].slots, durationMinutes);
        commonSlots = next;
    }

    const client = getLLMClient();
    const modelName = getModel();

    const availabilitySummary = allSlots.map(p => {
        const formatted = (p.slots || []).map(s => {
            const d = parseISO(s);
            return d ? `${formatDate(d)} at ${formatTime(d)}` : s;
        }).join(", ");
        return `${p.name}: [${formatted}]`;
    }).join("\n");

    const constraints = [];
    if (preferredDays?.length) constraints.push(`Preferred days: ${preferredDays.join(", ")}`);
    if (preferredTimeOfDay) constraints.push(`Preferred time of day: ${preferredTimeOfDay}`);
    if (meetingUrgency) constraints.push(`Urgency: ${meetingUrgency}`);
    if (title) constraints.push(`Meeting title: ${title}`);

    const userPrompt = [
        `Schedule a ${durationMinutes}-minute meeting.`,
        constraints.length ? `\nConstraints:\n${constraints.join("\n")}` : "",
        `\nParticipants Availability:`,
        availabilitySummary,
        commonSlots.length > 0 ? `\nOverlapping slots found: ${commonSlots.length}` : "\nNo direct overlaps found — please suggest best compromise times.",
        commonSlots.length > 0 ? `\nAvailable overlapping slots:\n${commonSlots.map(s => {
            const d = parseISO(s);
            return d ? `${formatDate(d)} at ${formatTime(d)}` : s;
        }).join("\n")}` : ""
    ].filter(Boolean).join("\n");

    const response = await client.chat.completions.create({
        model: modelName,
        messages: [
            { role: "system", content: SYSTEM_PROMPT },
            { role: "user", content: userPrompt }
        ],
        response_format: { type: "json_object" },
        temperature: 0.2,
        max_tokens: 1000
    });

    const content = response.choices[0]?.message?.content;
    if (!content) throw new Error("LLM returned empty response");

    const result = JSON.parse(content);

    return {
        meetingTitle: title || "Meeting",
        durationMinutes,
        participants: allSlots.map(p => p.name),
        commonSlotsFound: commonSlots.length,
        commonSlots: commonSlots.slice(0, 10),
        recommendedTime: result.recommendedTime,
        alternatives: result.alternatives || commonSlots.slice(0, 3),
        reasoning: result.reasoning || "",
        timeZoneSuggestions: result.timeZoneSuggestions || [],
        confidence: result.confidence || 0.0,
        negotiationNotes: result.negotiationNotes || "",
        analyzedAt: new Date().toISOString()
    };
}

export async function batchSuggestMeetings(args) {
    const results = [];
    for (const meeting of args.meetings) {
        const result = await suggestMeetingTime(meeting);
        results.push(result);
    }
    return {
        batchId: args.batchId || `batch_${Date.now()}`,
        totalMeetings: results.length,
        results
    };
}
