# calendar-negotiator

AI scheduling assistant with conflict detection and preference-aware recommendations

## Quick Start

```bash
npm install
cp .env.example .env
# Edit .env with your credentials
npm run dev
```

## Environment Variables

| Variable | Required |
|----------|----------|
| `OPENAI_API_KEY` | Required |

Copy `.env.example` to `.env` and fill in values.


## Tools

- **find_slots** — Find available meeting slots
- **suggest_time** — Suggest optimal meeting time

## Docker

```bash
docker build -t calendar-negotiator .
docker run -p 8080:8080 --env-file .env calendar-negotiator
```

## Health Check

```bash
curl http://localhost:8080/health
```

## API

Connect via MCP protocol:
- **SSE endpoint:** `http://localhost:8080/sse`
- **Message endpoint:** `http://localhost:8080/message`

## License

MIT
