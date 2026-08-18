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

const { testToolCall, TOOL_DEFINITIONS } = await import("../src/mcpServer.js");

describe("Calendar Negotiator MCP Server", () => {
    afterEach(() => {
        jest.clearAllMocks();
    });

    it("lists available tools", () => {
        expect(TOOL_DEFINITIONS).toHaveLength(3);
        expect(TOOL_DEFINITIONS[0].name).toBe("suggest_meeting_time");
        expect(TOOL_DEFINITIONS[1].name).toBe("find_overlapping_slots");
        expect(TOOL_DEFINITIONS[2].name).toBe("batch_schedule");
    });

    it("calls suggest_meeting_time with valid args", async () => {
        mockCreate.mockResolvedValue({
            choices: [{
                message: {
                    content: JSON.stringify({
                        recommendedTime: "2026-07-15T14:00:00Z",
                        alternatives: ["2026-07-15T15:00:00Z"],
                        reasoning: "Most participants available.",
                        timeZoneSuggestions: ["EST preferred"],
                        confidence: 0.88,
                        negotiationNotes: ""
                    })
                }
            }]
        });

        const response = await testToolCall("suggest_meeting_time", {
            title: "Team Sync",
            durationMinutes: 30,
            participantAvailabilities: [
                { name: "Alice", slots: ["2026-07-15T14:00:00Z", "2026-07-15T15:00:00Z"] },
                { name: "Bob", slots: ["2026-07-15T14:00:00Z", "2026-07-15T16:00:00Z"] }
            ],
            preferredTimeOfDay: "afternoon"
        });

        expect(response.content[0].type).toBe("text");
        const data = JSON.parse(response.content[0].text);
        expect(data.recommendedTime).toBe("2026-07-15T14:00:00Z");
        expect(data.participants).toContain("Alice");
    });

    it("calls find_overlapping_slots without LLM", async () => {
        const response = await testToolCall("find_overlapping_slots", {
            avail1: ["2026-07-15T10:00:00Z", "2026-07-15T11:00:00Z"],
            avail2: ["2026-07-15T11:00:00Z", "2026-07-15T12:00:00Z"],
            durationMinutes: 30
        });

        expect(response.content[0].type).toBe("text");
        const data = JSON.parse(response.content[0].text);
        expect(data.overlappingCount).toBe(1);
        expect(data.overlappingSlots[0]).toBe("2026-07-15T11:00:00Z");
    });

    it("rejects suggest_meeting_time with single participant", async () => {
        await expect(testToolCall("suggest_meeting_time", {
            participantAvailabilities: [
                { name: "Alice", slots: ["2026-07-15T10:00:00Z"] }
            ]
        })).rejects.toThrow(/At least 2/);
    });

    it("rejects unknown tool", async () => {
        await expect(testToolCall("unknown_tool", {})).rejects.toThrow("Unknown tool");
    });

    it("calls batch_schedule with valid args", async () => {
        mockCreate.mockResolvedValueOnce({
            choices: [{
                message: {
                    content: JSON.stringify({ recommendedTime: "2026-07-15T11:00:00Z", alternatives: [], reasoning: "Best", timeZoneSuggestions: [], confidence: 0.9, negotiationNotes: "" })
                }
            }]
        });

        const response = await testToolCall("batch_schedule", {
            meetings: [{
                participantAvailabilities: [
                    { name: "Alice", slots: ["2026-07-15T11:00:00Z"] },
                    { name: "Bob", slots: ["2026-07-15T11:00:00Z"] }
                ]
            }]
        });

        const data = JSON.parse(response.content[0].text);
        expect(data.totalMeetings).toBe(1);
    });
});
