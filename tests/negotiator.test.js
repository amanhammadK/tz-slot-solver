import { jest } from "@jest/globals";

const mockCreate = jest.fn();

jest.unstable_mockModule("../src/llm.js", () => {
    const mockClient = {
        chat: { completions: { create: mockCreate } }
    };
    return {
        getLLMClient: jest.fn(() => mockClient),
        getModel: jest.fn(() => "gpt-4o-mini")
    };
});

const { suggestMeetingTime, batchSuggestMeetings, findOverlappingSlots } = await import("../src/negotiator.js");

describe("Calendar Negotiator", () => {
    afterEach(() => {
        jest.clearAllMocks();
    });

    describe("findOverlappingSlots", () => {
        it("finds overlapping slots between two participants", () => {
            const result = findOverlappingSlots(
                ["2026-07-15T10:00:00Z", "2026-07-15T11:00:00Z", "2026-07-15T14:00:00Z"],
                ["2026-07-15T10:30:00Z", "2026-07-15T11:00:00Z", "2026-07-15T15:00:00Z"],
                30
            );
            expect(result).toContain("2026-07-15T11:00:00Z");
            expect(result.length).toBeGreaterThanOrEqual(1);
        });

        it("returns empty when no overlap", () => {
            const result = findOverlappingSlots(
                ["2026-07-15T10:00:00Z"],
                ["2026-07-15T11:00:00Z"],
                30
            );
            expect(result).toHaveLength(0);
        });
    });

    describe("suggestMeetingTime", () => {
        const avail1 = ["2026-07-15T10:00:00Z", "2026-07-15T11:00:00Z", "2026-07-15T14:00:00Z"];
        const avail2 = ["2026-07-15T10:30:00Z", "2026-07-15T11:00:00Z", "2026-07-15T15:00:00Z"];
        const avail3 = ["2026-07-15T11:00:00Z", "2026-07-15T14:30:00Z"];

        it("suggests meeting time using LLM", async () => {
            mockCreate.mockResolvedValue({
                choices: [{
                    message: {
                        content: JSON.stringify({
                            recommendedTime: "2026-07-15T11:00:00Z",
                            alternatives: ["2026-07-15T14:00:00Z"],
                            reasoning: "Best overlap for all participants.",
                            timeZoneSuggestions: ["All in same timezone"],
                            confidence: 0.95,
                            negotiationNotes: "No trade-offs needed."
                        })
                    }
                }]
            });

            const result = await suggestMeetingTime({
                title: "Sprint Planning",
                durationMinutes: 30,
                participantAvailabilities: [
                    { name: "Alice", slots: avail1 },
                    { name: "Bob", slots: avail2 },
                    { name: "Charlie", slots: avail3 }
                ],
                preferredTimeOfDay: "morning",
                meetingUrgency: "high"
            });

            expect(result.meetingTitle).toBe("Sprint Planning");
            expect(result.recommendedTime).toBe("2026-07-15T11:00:00Z");
            expect(result.commonSlotsFound).toBeGreaterThan(0);
            expect(result.participants).toContain("Alice");
            expect(result.participants).toContain("Bob");
        });

        it("handles LLM returning empty content", async () => {
            mockCreate.mockResolvedValue({
                choices: [{ message: { content: null } }]
            });

            await expect(suggestMeetingTime({
                participantAvailabilities: [
                    { name: "Alice", slots: avail1 },
                    { name: "Bob", slots: avail2 }
                ]
            })).rejects.toThrow("LLM returned empty response");
        });

        it("rejects with fewer than 2 participants", async () => {
            await expect(suggestMeetingTime({
                participantAvailabilities: [
                    { name: "Alice", slots: avail1 }
                ]
            })).rejects.toThrow("At least 2 participants");
        });

        it("handles API errors", async () => {
            mockCreate.mockRejectedValue(new Error("OpenAI API error"));

            await expect(suggestMeetingTime({
                participantAvailabilities: [
                    { name: "Alice", slots: avail1 },
                    { name: "Bob", slots: avail2 }
                ]
            })).rejects.toThrow("OpenAI API error");
        });

        it("handles malformed JSON", async () => {
            mockCreate.mockResolvedValue({
                choices: [{ message: { content: "bad json" } }]
            });

            await expect(suggestMeetingTime({
                participantAvailabilities: [
                    { name: "Alice", slots: avail1 },
                    { name: "Bob", slots: avail2 }
                ]
            })).rejects.toThrow(SyntaxError);
        });
    });

    describe("batchSuggestMeetings", () => {
        it("processes batch scheduling requests", async () => {
            mockCreate
                .mockResolvedValueOnce({
                    choices: [{
                        message: {
                            content: JSON.stringify({ recommendedTime: "2026-07-15T11:00:00Z", alternatives: [], reasoning: "Best time", timeZoneSuggestions: [], confidence: 0.9, negotiationNotes: "" })
                        }
                    }]
                })
                .mockResolvedValueOnce({
                    choices: [{
                        message: {
                            content: JSON.stringify({ recommendedTime: "2026-07-16T14:00:00Z", alternatives: [], reasoning: "Afternoon works", timeZoneSuggestions: [], confidence: 0.85, negotiationNotes: "" })
                        }
                    }]
                });

            const result = await batchSuggestMeetings({
                meetings: [
                    {
                        title: "Standup",
                        durationMinutes: 15,
                        participantAvailabilities: [
                            { name: "Alice", slots: ["2026-07-15T11:00:00Z"] },
                            { name: "Bob", slots: ["2026-07-15T11:00:00Z"] }
                        ]
                    },
                    {
                        title: "Workshop",
                        durationMinutes: 60,
                        participantAvailabilities: [
                            { name: "Alice", slots: ["2026-07-16T14:00:00Z"] },
                            { name: "Bob", slots: ["2026-07-16T14:00:00Z"] }
                        ]
                    }
                ]
            });

            expect(result.totalMeetings).toBe(2);
            expect(result.results).toHaveLength(2);
        });
    });
});
