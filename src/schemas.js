import { z } from "zod";

const availabilitySlot = z.string().regex(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/, "Must be ISO 8601 datetime");

export const participantSchema = z.object({
    name: z.string().min(1, "Participant name required").describe("Participant name or email"),
    slots: z.array(availabilitySlot).min(1, "At least one availability slot required").describe("Array of ISO 8601 datetime strings representing available slots")
});

export const suggestMeetingSchema = z.object({
    title: z.string().optional().describe("Meeting title or agenda"),
    durationMinutes: z.number().int().positive().max(480).default(30).describe("Meeting duration in minutes"),
    participantAvailabilities: z.array(participantSchema).min(2, "At least 2 participants required").max(50).describe("Array of participants with their available time slots"),
    preferredDays: z.array(z.string()).optional().describe("Preferred days of week (e.g. Monday, Tuesday)"),
    preferredTimeOfDay: z.enum(["morning", "afternoon", "evening"]).optional().describe("Preferred time of day"),
    meetingUrgency: z.enum(["low", "medium", "high"]).optional().default("medium").describe("How soon the meeting needs to happen"),
    timeZone: z.string().optional().describe("Primary time zone for the meeting")
});

export const batchScheduleSchema = z.object({
    meetings: z.array(suggestMeetingSchema).min(1).max(20),
    batchId: z.string().optional()
});
