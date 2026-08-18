# Calendar Negotiator

<p align="center">
  <img src="https://img.shields.io/badge/version-2.0.0-blue.svg" alt="Version">
  <img src="https://img.shields.io/badge/license-MIT-green.svg" alt="License">
  <img src="https://img.shields.io/badge/node-20.x-brightgreen.svg" alt="Node.js">
  <img src="https://img.shields.io/badge/MCP-Server-orange.svg" alt="MCP">
  <img src="https://img.shields.io/badge/LLM-OpenAI-purple.svg" alt="LLM">
</p>

<p align="center">
  <b>AI-Powered Meeting Scheduling and Calendar Negotiation</b><br>
  <i>Analyzes participant availability, time zones, preferences, and urgency to find the optimal meeting slot — with reasoning.</i>
</p>

---

## What It Does

Calendar Negotiator is an MCP server that finds optimal meeting times by analyzing overlapping availability across multiple participants. It considers time zone differences, preferred days and times of day, meeting urgency, and fairness — then recommends the best slot with alternatives and reasoning.

Includes a fast utility for finding overlapping time slots between two participants without any LLM call.

### Core Capabilities

| Capability | Description |
|-----------|-------------|
| Smart Scheduling | LLM analyzes availability, preferences, and constraints to recommend the best meeting time |
| Overlap Detection | Fast pure-function utility to find overlapping slots (no LLM cost) |
| Multi-Participant | Supports 2-50 participants per meeting |
| Preference-Aware | Considers preferred days, time of day, and meeting urgency |
| Time Zone Handling | Normalizes availability across time zones using ISO 8601 |
| Alternatives | Returns multiple alternative time suggestions |
| Reasoning | Explains why a particular time was chosen, including trade-off notes |
| Batch Scheduling | Schedule multiple meetings in a single call |

---

## Architecture

```
┌──────────────────────────────────────────────────┐
│              MCP Client / Host                    │
└─────────────────────┬────────────────────────────┘
                      │ MCP Protocol
┌─────────────────────▼────────────────────────────┐
│           Calendar Negotiator Server              │
│                                                   │
│  ┌───────────────────┐  ┌────────────────────┐   │
│  │  suggest_meeting  │  │  find_overlapping  │   │
│  │  _time            │  │  _slots (no LLM)   │   │
│  └────────┬──────────┘  └────────┬───────────┘   │
│           │                      │               │
│  ┌────────▼──────────────────────▼──────────┐    │
│  │  Overlap Calculator (interval arithmetic) │    │
│  └────────┬─────────────────────────────────┘    │
│           │                                      │
│  ┌────────▼─────────────────────────────────┐    │
│  │  LLM Analysis (preferences, trade-offs)  │    │
│  └────────┬─────────────────────────────────┘    │
│           │                                      │
│  ┌────────▼─────────────────────────────────┐    │
│  │  Recommendation + Alternatives + Reasoning│    │
│  └──────────────────────────────────────────┘    │
└──────────────────────────────────────────────────┘
```

---

## Quick Start

### Prerequisites

- Node.js 18+
- An OpenAI API key (or LiteLLM proxy URL)

### Installation

```bash
git clone https://github.com/your-org/calendar-negotiator.git
cd calendar-negotiator
npm install
cp .env.example .env
```

### Run the Server

```bash
node index.js
```

---

## MCP Tools

### `suggest_meeting_time`

Suggest optimal meeting times given participant availability.

**Input:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `participantAvailabilities` | array | Yes | Array of participants with ISO 8601 time slots (min 2) |
| `title` | string | No | Meeting title or agenda |
| `durationMinutes` | number | No | Duration in minutes (default: 30, max: 480) |
| `preferredDays` | string[] | No | Preferred days of week |
| `preferredTimeOfDay` | enum | No | `morning`, `afternoon`, or `evening` |
| `meetingUrgency` | enum | No | `low`, `medium` (default), or `high` |
| `timeZone` | string | No | Primary time zone |

Each participant object:

```json
{
  "name": "Alice",
  "slots": ["2026-08-15T10:00:00Z", "2026-08-15T14:00:00Z", "2026-08-15T15:00:00Z"]
}
```

**Output:**

```json
{
  "meetingTitle": "Sprint Planning",
  "durationMinutes": 30,
  "participants": ["Alice", "Bob", "Charlie"],
  "commonSlotsFound": 5,
  "commonSlots": ["2026-08-15T14:00:00Z", "2026-08-15T15:00:00Z"],
  "recommendedTime": "2026-08-15T14:00:00Z",
  "alternatives": ["2026-08-15T15:00:00Z", "2026-08-16T10:00:00Z"],
  "reasoning": "All three participants are available at 2 PM. This is the earliest mutually available slot with the highest participant coverage.",
  "timeZoneSuggestions": ["All participants appear to be in UTC"],
  "confidence": 0.92,
  "negotiationNotes": "No trade-offs needed.",
  "analyzedAt": "2026-08-15T10:30:00Z"
}
```

### `find_overlapping_slots`

Fast utility to find overlapping time slots between two participants. No LLM call.

**Input:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `avail1` | string[] | Yes | First participant's ISO 8601 slots |
| `avail2` | string[] | Yes | Second participant's ISO 8601 slots |
| `durationMinutes` | number | No | Required duration (default: 30) |

**Output:**

```json
{
  "overlappingSlots": ["2026-08-15T11:00:00Z"],
  "overlappingCount": 1
}
```

### `batch_schedule`

Schedule multiple meetings in one call. Each entry has its own participants, duration, and preferences.

---

## How It Works

1. **Parse** all ISO 8601 availability slots for each participant
2. **Find overlaps** using interval arithmetic (max of starts, min of ends)
3. **Iterate** across participants to find mutually available windows
4. **Build context** with participant names, formatted times, and constraints
5. **LLM analyzes** the context and recommends the optimal slot
6. **Return** recommendation with alternatives and reasoning

---

## Configuration

| Env Variable | Required | Default | Description |
|-------------|----------|---------|-------------|
| `OPENAI_API_KEY` | Yes* | -- | OpenAI API key |
| `LITELLM_BASE_URL` | No | -- | LiteLLM proxy URL |
| `LITELLM_API_KEY` | No* | -- | LiteLLM API key |
| `LLM_MODEL` | No | `gpt-4o-mini` | Model name |

---

## Testing

```bash
npm test
```

---

## Development

| Command | Description |
|---------|-------------|
| `npm start` | Start the MCP server |
| `npm test` | Run test suite |
| `npm run lint` | Lint with ESLint |
| `npm run format` | Format with Prettier |

---

## License

MIT
