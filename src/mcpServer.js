import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { CallToolRequestSchema, ListToolsRequestSchema } from "@modelcontextprotocol/sdk/types.js";
import { suggestMeetingSchema, batchScheduleSchema } from "./schemas.js";
import { suggestMeetingTime, batchSuggestMeetings, findOverlappingSlots } from "./negotiator.js";

export const SERVER_NAME = "calendar-negotiator";
export const SERVER_VERSION = "2.0.0";

export const TOOL_DEFINITIONS = [
    {
        name: "suggest_meeting_time",
        description: "Suggest optimal meeting times given participant availability. Uses LLM to analyze preferences, time zones, and constraints to recommend the best slot.",
        inputSchema: {
            type: "object",
            properties: {
                title: { type: "string", description: "Meeting title or agenda" },
                durationMinutes: { type: "number", description: "Meeting duration in minutes (default: 30)" },
                participantAvailabilities: {
                    type: "array",
                    items: {
                        type: "object",
                        properties: {
                            name: { type: "string" },
                            slots: { type: "array", items: { type: "string" } }
                        }
                    },
                    description: "Participants with their available ISO 8601 time slots"
                },
                preferredDays: { type: "array", items: { type: "string" }, description: "Preferred days of week" },
                preferredTimeOfDay: { type: "string", enum: ["morning", "afternoon", "evening"], description: "Preferred time of day" },
                meetingUrgency: { type: "string", enum: ["low", "medium", "high"], description: "Meeting urgency" }
            },
            required: ["participantAvailabilities"]
        }
    },
    {
        name: "find_overlapping_slots",
        description: "Quick utility to find overlapping time slots between two participants' availability without LLM call.",
        inputSchema: {
            type: "object",
            properties: {
                avail1: { type: "array", items: { type: "string" }, description: "First participant's available slots" },
                avail2: { type: "array", items: { type: "string" }, description: "Second participant's available slots" },
                durationMinutes: { type: "number", description: "Required meeting duration in minutes" }
            },
            required: ["avail1", "avail2"]
        }
    },
    {
        name: "batch_schedule",
        description: "Schedule multiple meetings in batch. Each meeting entry has its own participants, duration, and preferences.",
        inputSchema: {
            type: "object",
            properties: {
                meetings: {
                    type: "array",
                    items: { type: "object" },
                    description: "Array of meeting scheduling requests"
                },
                batchId: { type: "string", description: "Optional batch identifier" }
            },
            required: ["meetings"]
        }
    }
];

export function createServer() {
    return new Server(
        { name: SERVER_NAME, version: SERVER_VERSION },
        { capabilities: { tools: {} } }
    );
}

export async function handleToolCall(name, args) {
    if (name === "suggest_meeting_time") {
        const parsed = suggestMeetingSchema.parse(args);
        return await suggestMeetingTime(parsed);
    }

    if (name === "find_overlapping_slots") {
        const { avail1, avail2, durationMinutes } = args;
        const overlaps = findOverlappingSlots(avail1, avail2, durationMinutes || 30);
        return {
            avail1,
            avail2,
            durationMinutes: durationMinutes || 30,
            overlappingSlots: overlaps,
            overlappingCount: overlaps.length
        };
    }

    if (name === "batch_schedule") {
        const parsed = batchScheduleSchema.parse(args);
        return await batchSuggestMeetings(parsed);
    }

    throw new Error(`Unknown tool: ${name}`);
}

export function setupServer() {
    const server = createServer();

    server.setRequestHandler(ListToolsRequestSchema, async () => ({
        tools: TOOL_DEFINITIONS
    }));

    server.setRequestHandler(CallToolRequestSchema, async (request) => {
        try {
            const { name, arguments: args } = request.params;
            const result = await handleToolCall(name, args);
            return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
        } catch (error) {
            if (error.name === "ZodError") {
                throw new Error(`Validation Error: ${error.message}`, { cause: error });
            }
            throw error;
        }
    });

    return server;
}

export async function testToolCall(name, args) {
    const result = await handleToolCall(name, args);
    return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
}
