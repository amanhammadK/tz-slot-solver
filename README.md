# tz-slot-solver

Multi-timezone availability intersection and fairness-weighted meeting slot solver CLI using Python's IANA `zoneinfo` and RFC 5545 `.ics` busy blocks.

Built for distributed engineering teams spanning wide timezone gaps (`America/Los_Angeles`, `Europe/London`, `Asia/Karachi`, `Asia/Tokyo`). Instead of maximizing raw overlap at the expense of one region's sleep schedule, `tz-slot-solver` computes exact DST-aware availability intersections and ranks candidate windows with a fairness pain-index that penalizes concentrated off-hours discomfort.

Pure Python 3.10+ standard library runtime with zero mandatory third-party dependencies.

## Architecture

```text
  Team JSON / CLI -p specs        RFC 5545 .ics calendars
  (IANA TZ, core/flex hours)      (VEVENT, TZID, RRULE, EXDATE)
             |                                |
             v                                v
   +-------------------+            +-------------------+
   | loader.py / tz.py |            |     ics_io.py     |
   | IANA zoneinfo +   |            | Line unfolding +  |
   | DST transition    |            | DST-safe RRULE    |
   | detector          |            | expansion         |
   +---------+---------+            +---------+---------+
             |                                |
             +---------------+----------------+
                             v
                   +-------------------+
                   |   intervals.py    |
                   | Expand local days |
                   | Pad & subtract    |
                   | busy -> intersect |
                   +---------+---------+
                             |
                             v
                   +-------------------+
                   |    scoring.py     |
                   | Minute-sampled    |
                   | pain + minimax +  |
                   | spread / history  |
                   +---------+---------+
                             |
                             v
                   +-------------------+
                   |   formatters.py   |
                   | ASCII table /     |
                   | 24h matrix / JSON |
                   | / .ics invite     |
                   +-------------------+
```

## Installation

```bash
pip install git+https://github.com/amanhammadK/tz-slot-solver.git
```

On Linux and macOS, `zoneinfo` uses the operating system IANA timezone database. On Windows, you can optionally install `tzdata` (`pip install tzdata`) for the complete IANA registry; when `tzdata` is absent, `tz-slot-solver` automatically falls back to its built-in modern DST rule table covering major global IANA zones.

## Quick Start

### 1. Solve across four global timezones

```bash
tz-slot-solver solve \
  -p "SF=America/Los_Angeles@09:00-17:00" \
  -p "London=Europe/London@09:00-17:00" \
  -p "Karachi=Asia/Karachi@09:00-17:00" \
  -p "Tokyo=Asia/Tokyo@09:00-17:00" \
  --from 2026-03-09 --to 2026-03-09 \
  --duration 60 --top 3 --allow-outside --distinct
```

Sample output:

```text
tz-slot-solver :: Multi-Timezone Fairness Ranking
Window   : 2026-03-09 00:00Z -> 2026-03-10 00:00Z
Meeting  : 60m (step 30m, buffer 0m, equity_weight=0.60)
Evaluated: 33 valid candidate slot(s) across 4 participant(s)
DST Watch:
  - America/Los_Angeles: 2026-03-08 10:00Z (PST -> PDT, +60m)

+---+-------+---------------------+------------------------+---------------------------+----------------------------+----------------------------+---------------------------+
| # | Score | Pain (Avg/Max/Gini) | UTC                    | SF (America/Los_Angeles)  | London (Europe/London)     | Karachi (Asia/Karachi)     | Tokyo (Asia/Tokyo)        |
+---+-------+---------------------+------------------------+---------------------------+----------------------------+----------------------------+---------------------------+
| 1 |  39.7 | 4.39 / 8.51 / 0.48  | Mon 03-09 12:30-13:30Z | Mon 05:30-06:30 PDT [off] | Mon 12:30-13:30 GMT [core] | Mon 17:30-18:30 PKT [late] | Mon 21:30-22:30 JST [off] |
| 2 |  30.6 | 5.06 / 16.42 / 0.65 | Mon 03-09 11:30-12:30Z | Mon 04:30-05:30 PDT [off] | Mon 11:30-12:30 GMT [core] | Mon 16:30-17:30 PKT [late] | Mon 20:30-21:30 JST [off] |
| 3 |  30.3 | 5.32 / 16.42 / 0.61 | Mon 03-09 13:30-14:30Z | Mon 06:30-07:30 PDT [off] | Mon 13:30-14:30 GMT [core] | Mon 18:30-19:30 PKT [late] | Mon 22:30-23:30 JST [off] |
+---+-------+---------------------+------------------------+---------------------------+----------------------------+----------------------------+---------------------------+
Legend: Score 0-100 (higher is fairer) | Bands: [core]=working hours, [early]/[late]=flex stretch, [off]=outside flex, [wknd]=weekend
```

### 2. Inspect a 24-hour UTC overlap matrix

```bash
tz-slot-solver matrix \
  -p "SF=America/Los_Angeles" \
  -p "London=Europe/London" \
  -p "Karachi=Asia/Karachi" \
  -p "Tokyo=Asia/Tokyo" \
  --date 2026-03-09
```

Sample output:

```text
24-Hour UTC Availability Matrix for 2026-03-09
Symbols: C=core  f=flex  .=off/weekend  X=busy

Participant (Timezone / Offset)    | 00 01 02 03 04 05 06 07 08 09 10 11 12 13 14 15 16 17 18 19 20 21 22 23
-----------------------------------+------------------------------------------------------------------------
SF (America/Los_Angeles UTC-07:00) |  .  .  .  .  .  .  .  .  .  .  .  .  .  .  f  f  C  C  C  C  C  C  C  C
London (Europe/London UTC+00:00)   |  .  .  .  .  .  .  .  f  f  C  C  C  C  C  C  C  C  f  f  f  f  .  .  .
Karachi (Asia/Karachi UTC+05:00)   |  .  .  f  f  C  C  C  C  C  C  C  C  f  f  f  f  .  .  .  .  .  .  .  .
Tokyo (Asia/Tokyo UTC+09:00)       |  C  C  C  C  C  C  C  C  f  f  f  f  .  .  .  .  .  .  .  .  .  .  f  f
```

### 3. Check staggered DST transitions across regions

```bash
tz-slot-solver check-dst \
  --tz America/Los_Angeles --tz Europe/London \
  --tz Asia/Karachi --tz Asia/Tokyo \
  --from 2026-03-01 --to 2026-03-31
```

Sample output:

```text
DST Transitions (2026-03-01 -> 2026-04-01)
+---------------------+----------------------+------------+-------+
| Timezone            | Transition (UTC)     | Abbrev     | Shift |
+---------------------+----------------------+------------+-------+
| America/Los_Angeles | 2026-03-08 10:00 UTC | PST -> PDT | +60m  |
| Europe/London       | 2026-03-29 01:00 UTC | GMT -> BST | +60m  |
+---------------------+----------------------+------------+-------+
```

### 4. Team JSON config with `.ics` calendars and invite export

Create a `team.json` file combining working hours, custom workdays, historical pain for rotation equity, inline JSON busy blocks, and `.ics` calendar files:

```json
{
  "participants": [
    {
      "name": "Alice",
      "timezone": "America/Los_Angeles",
      "email": "alice@example.com",
      "working_hours": {
        "core": "09:00-17:00",
        "flex": "07:00-20:00",
        "avoid_lunch": "12:00-13:00"
      },
      "ics": "calendars/alice.ics",
      "history_pain": 4.5
    },
    {
      "name": "Bilal",
      "timezone": "Asia/Karachi",
      "email": "bilal@example.com",
      "working_hours": {
        "core": "09:00-18:00",
        "flex": "08:00-21:00",
        "workdays": ["mon", "tue", "wed", "thu", "fri"]
      },
      "busy": [
        {"start": "2026-03-09T14:00:00+05:00", "end": "2026-03-09T15:30:00+05:00"}
      ]
    }
  ]
}
```

Solve and export the winning slot to an RFC 5545 `.ics` invite:

```bash
tz-slot-solver solve --config team.json \
  --from 2026-03-09 --days 5 \
  --duration 45 --buffer 15 --distinct \
  --ics-out sync_invite.ics \
  --title "Distributed Architecture Review"
```

## Fairness Pain-Index Model

Every candidate slot is sampled in UTC and mapped into each participant's local IANA timezone (preserving exact offsets across DST transitions):

1. **Core hours (`0.0` pain):** Minutes inside a participant's declared `core` range incur zero discomfort (or `+0.35` if overlapping an optional `avoid_lunch` window).
2. **Flex stretch (`0.0` to `3.0` pain):** Minutes between `core` and `flex` scale quadratically as a fraction of declared flex headroom, so hitting the early flex boundary (e.g., `07:00`) and late flex boundary (e.g., `21:00`) carry equal discomfort.
3. **Outside flex (`> 3.0` pain):** Minutes beyond `flex` add a steep quadratic penalty (`3.0 + 3.0 * h + 1.5 * h^2`) to discourage deep-night wakeups.
4. **Cross-region equity objective:**
   ```text
   penalty_index = mean_pain + equity_weight * (0.6 * max_effective_pain + 0.4 * std_effective_pain)
   fairness_score = 100 / (1 + 0.18 * penalty_index)
   ```
   When participants supply `history_pain` from prior meetings, the solver balances cumulative discomfort so recurring meetings rotate burden instead of penalizing the same timezone every week.

## CLI Reference

| Subcommand | Purpose | Key Flags |
| --- | --- | --- |
| `solve` | Intersect availability and rank slots by fairness | `--config`, `-p/--participant`, `--ics`, `--from`, `--to`, `--days`, `--duration`, `--step`, `--top`, `--buffer`, `--strict-core`, `--allow-outside`, `--allow-weekends`, `--equity-weight`, `--history-weight`, `--distinct`, `--format {table,json,ics}`, `--slot-index`, `--ics-out`, `--title`, `--location`, `--organizer` |
| `matrix` | Print 24-hour UTC overlap grid for one date | `--config`, `-p/--participant`, `--ics`, `--date YYYY-MM-DD` |
| `inspect-ics` | Parse and list busy blocks from an `.ics` file | `path`, `--tz`, `--from`, `--to`, `--format {table,json}` |
| `check-dst` | List DST offset transitions in a date range | `--config`, `--tz`, `--from`, `--to`, `--format {table,json}` |

Exit codes:
- `0`: Success (valid slots found or inspection completed).
- `2`: Invalid CLI arguments, malformed config/ICS, or unknown timezone.
- `3`: No valid meeting slots found for the requested constraints (diagnostics printed).

## Development and Testing

```bash
pip install -e ".[dev]"
ruff format --check src tests
ruff check src tests
pytest -q
```

## License

MIT License. Copyright (c) 2026 Aman Hammad.
