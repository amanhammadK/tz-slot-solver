# Calendar Negotiator

**LLM-powered calendar negotiation MCP server** — AI-driven meeting scheduling that analyzes participant availability, time zone differences, preferences, and urgency to suggest optimal meeting times. Includes a fast utility for finding overlapping slots without LLM calls.

Sellable as a standalone MCP agent or integrated into scheduling/productivity workflows on [nxm.io](https://nxm.io). Supports OpenAI and any LLM backend via LiteLLM proxy.

---

## What It Does

| Capability | Description |
|-----------|-------------|
| Smart Scheduling | LLM analyzes participant availability, preferences, time zones, and urgency to suggest the best meeting time |
| Overlap Detection | Fast utility to find overlapping time slots between participants (no LLM cost) |
| Multi-Participant | Supports 2-50 participants per meeting |
| Preference-Aware | Considers preferred days of week, time of day (morning/afternoon/evening), and meeting urgency |
| Alternatives | Returns multiple alternative time suggestions sorted by quality |
| Reasoning | Explains why a particular time was chosen, including trade-off notes |
| Batch Scheduling | Schedule multiple meetings in a single call |
| LiteLLM Compatible | Use any LLM backend via LiteLLM proxy |

---

## Architecture

```
User/MCP Client
      |
      v
   MCP Server (stdio)
      |
      v
   Handler (handleToolCall) ── Zod validation
      |
      +── suggest_meeting_time ── findOverlappingSlots() ── LLM analysis
      |                                                   └─ recommendedTime
      |                                                   └─ alternatives
      |                                                   └─ reasoning
      |
      +── find_overlapping_slots ── pure function, no LLM call
      |
      +── batch_schedule ── loop over meetings
```

Scheduling logic flow:
1. Parse all ISO 8601 availability slots
2. Find overlapping windows using interval arithmetic
3. Build context with participant names, formatted times, preferences
4. LLM analyzes context and recommends optimal time
5. Return recommendation with reasoning and alternatives

---

## Tools

### 1. `suggest_meeting_time`

Suggest optimal meeting times given participant availability.

**Input:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `participantAvailabilities` | array | yes | Array of participants with their available ISO 8601 time slots (min 2) |
| `title` | string | no | Meeting title or agenda |
| `durationMinutes` | number | no | Meeting duration (default: 30, max: 480) |
| `preferredDays` | string[] | no | Preferred days of week (e.g. `["Monday", "Wednesday"]`) |
| `preferredTimeOfDay` | enum | no | `morning`, `afternoon`, or `evening` |
| `meetingUrgency` | enum | no | `low`, `medium` (default), or `high` |
| `timeZone` | string | no | Primary time zone for the meeting |

Each participant object:
```json
{
  "name": "Alice",
  "slots": ["2026-07-15T10:00:00Z", "2026-07-15T14:00:00Z", "2026-07-15T15:00:00Z"]
}
```

**Output:**

```json
{
  "meetingTitle": "Sprint Planning",
  "durationMinutes": 30,
  "participants": ["Alice", "Bob", "Charlie"],
  "commonSlotsFound": 5,
  "commonSlots": ["2026-07-15T14:00:00Z", "2026-07-15T15:00:00Z"],
  "recommendedTime": "2026-07-15T14:00:00Z",
  "alternatives": ["2026-07-15T15:00:00Z", "2026-07-16T10:00:00Z"],
  "reasoning": "All three participants are available at 2 PM. Alice and Bob prefer afternoons. This is the earliest mutually available slot with the highest participant coverage.",
  "timeZoneSuggestions": ["All participants appear to be in UTC±0 timezone"],
  "confidence": 0.92,
  "negotiationNotes": "No trade-offs needed — all participants available at this time.",
  "analyzedAt": "2026-07-15T10:30:00Z"
}
```

### 2. `find_overlapping_slots`

Fast utility to find overlapping time slots between two participants. No LLM call — instant response.

**Input:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `avail1` | string[] | yes | First participant's ISO 8601 slots |
| `avail2` | string[] | yes | Second participant's ISO 8601 slots |
| `durationMinutes` | number | no | Required meeting duration (default: 30) |

**Output:**

```json
{
  "avail1": ["2026-07-15T10:00:00Z", "2026-07-15T11:00:00Z"],
  "avail2": ["2026-07-15T11:00:00Z", "2026-07-15T12:00:00Z"],
  "durationMinutes": 30,
  "overlappingSlots": ["2026-07-15T11:00:00Z"],
  "overlappingCount": 1
}
```

### 3. `batch_schedule`

Schedule multiple meetings in one call.

---

## Installation

### Prerequisites

- Node.js 18+
- An OpenAI API key (or LiteLLM proxy URL)

### Setup

```bash
git clone https://github.com/amanhammadK/calendar-negotiator.git
cd calendar-negotiator
npm install
cp .env.example .env
# Edit .env and add your OPENAI_API_KEY
npm start
```

---

## Configuration

| Env Variable | Required | Default | Description |
|-------------|----------|---------|-------------|
| `OPENAI_API_KEY` | Yes* | — | OpenAI API key |
| `LITELLM_BASE_URL` | No | — | LiteLLM proxy URL |
| `LITELLM_API_KEY` | No* | — | LiteLLM API key |
| `LLM_MODEL` | No | `gpt-4o-mini` | Model name |

---

## Use Cases

- **Remote teams** — Schedule across time zones without back-and-forth
- **Recruiting** — Coordinate interview slots with multiple interviewers
- **Consulting** — Find availability across client and internal teams
- **Event planning** — Schedule meetings with external participants
- **Productivity tools** — Add AI scheduling to calendar apps

---

## Pricing

Suggested marketplace price: **$45 - $100** (one-time or subscription via nxm.io)

---

## License

MIT