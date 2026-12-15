"""Pure-stdlib RFC 5545 iCalendar (.ics) busy-block parser and invite generator.

Handles line unfolding, nested VALARM blocks, TZID/Windows timezone aliases,
all-day VALUE=DATE events, ISO-8601 DURATION, STATUS:CANCELLED / TRANSP:TRANSPARENT
filtering, EXDATE exclusions, and DST-preserving DAILY/WEEKLY RRULE expansion.
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from .intervals import clip_intervals, merge_intervals
from .models import CandidateSlot, Interval, Participant
from .tz import resolve_timezone

_RRULE_WEEKDAY: dict[str, int] = {
    "MO": 0,
    "TU": 1,
    "WE": 2,
    "TH": 3,
    "FR": 4,
    "SA": 5,
    "SU": 6,
}

_DURATION_RE = re.compile(
    r"^(?P<sign>[+-])?P(?:(?P<weeks>\d+)W|(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?$"
)


class ICSParseError(ValueError):
    """Raised when an .ics payload cannot be parsed."""


def unfold_ics_lines(raw_text: str) -> list[str]:
    """Unfold RFC 5545 folded lines (CRLF/LF followed by a single space or tab)."""
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    unfolded: list[str] = []
    for line in normalized.split("\n"):
        if line.startswith((" ", "\t")):
            if unfolded:
                unfolded[-1] += line[1:]
        elif line:
            unfolded.append(line)
    return unfolded


def _parse_content_line(line: str) -> tuple[str, dict[str, str], str] | None:
    """Split an RFC 5545 content line into (NAME, params_dict, value)."""
    in_quotes = False
    colon_idx = -1
    for idx, ch in enumerate(line):
        if ch == '"':
            in_quotes = not in_quotes
        elif ch == ":" and not in_quotes:
            colon_idx = idx
            break
    if colon_idx < 0:
        return None

    head = line[:colon_idx]
    value = line[colon_idx + 1 :]

    # Split head on semicolons outside quotes
    parts: list[str] = []
    buf: list[str] = []
    in_quotes = False
    for ch in head:
        if ch == '"':
            in_quotes = not in_quotes
            buf.append(ch)
        elif ch == ";" and not in_quotes:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    parts.append("".join(buf))

    prop_name = parts[0].strip().upper()
    params: dict[str, str] = {}
    for p in parts[1:]:
        if "=" in p:
            k, v = p.split("=", 1)
            params[k.strip().upper()] = v.strip().strip('"')
    return prop_name, params, value.strip()


def parse_ics_duration(spec: str) -> timedelta:
    """Parse an RFC 5545 DURATION value such as 'PT1H30M' or 'P1D'."""
    match = _DURATION_RE.match(spec.strip().upper())
    if not match:
        raise ICSParseError(f"Unsupported ICS DURATION value: {spec!r}")
    sign = -1 if match.group("sign") == "-" else 1
    weeks = int(match.group("weeks") or 0)
    days = int(match.group("days") or 0)
    hours = int(match.group("hours") or 0)
    minutes = int(match.group("minutes") or 0)
    seconds = int(match.group("seconds") or 0)
    td = timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds)
    return td * sign


def _parse_ics_datetime(
    value: str,
    params: dict[str, str],
    default_tz_name: str,
) -> tuple[datetime, bool, str]:
    """Parse an ICS date or date-time value.

    Returns ``(aware_datetime_in_source_tz, is_all_day, tz_name_used)``.
    """
    val = value.strip()
    is_date_only = params.get("VALUE", "").upper() == "DATE" or (len(val) == 8 and val.isdigit())
    tz_name = params.get("TZID") or default_tz_name
    tz = resolve_timezone(tz_name)

    if is_date_only:
        try:
            d = date(int(val[0:4]), int(val[4:6]), int(val[6:8]))
        except ValueError as exc:
            raise ICSParseError(f"Invalid ICS DATE value: {value!r}") from exc
        return datetime.combine(d, time(0, 0), tzinfo=tz), True, tz_name

    is_utc = val.endswith("Z")
    core = val[:-1] if is_utc else val
    if "T" not in core or len(core) < 15:
        raise ICSParseError(f"Invalid ICS DATETIME value: {value!r}")
    try:
        dt_naive = datetime(
            int(core[0:4]),
            int(core[4:6]),
            int(core[6:8]),
            int(core[9:11]),
            int(core[11:13]),
            int(core[13:15]),
        )
    except ValueError as exc:
        raise ICSParseError(f"Invalid ICS DATETIME value: {value!r}") from exc

    if is_utc:
        return dt_naive.replace(tzinfo=timezone.utc), False, "UTC"
    return dt_naive.replace(tzinfo=tz), False, tz_name


def _parse_rrule(value: str) -> dict[str, str]:
    parts: dict[str, str] = {}
    for item in value.split(";"):
        if "=" in item:
            k, v = item.split("=", 1)
            parts[k.strip().upper()] = v.strip().upper()
    return parts


def _expand_recurrence(
    start_local: datetime,
    duration: timedelta,
    is_all_day: bool,
    rrule_str: str,
    exdates_utc: set[datetime],
    window_start: datetime | None,
    window_end: datetime | None,
) -> list[Interval]:
    """Expand DAILY or WEEKLY RRULE while preserving local wall-clock time across DST."""
    rule = _parse_rrule(rrule_str)
    freq = rule.get("FREQ")
    if freq not in {"DAILY", "WEEKLY"}:
        # Unsupported recurrence frequency (e.g. MONTHLY/YEARLY): fall back to base instance
        s_utc = start_local.astimezone(timezone.utc)
        if s_utc in exdates_utc:
            return []
        return [Interval(s_utc, s_utc + duration)]

    interval = max(1, int(rule.get("INTERVAL", "1")))
    max_count = int(rule["COUNT"]) if "COUNT" in rule and rule["COUNT"].isdigit() else None

    until_utc: datetime | None = None
    if "UNTIL" in rule:
        raw_until = rule["UNTIL"]
        u_dt, _, _ = _parse_ics_datetime(raw_until, {}, "UTC")
        until_utc = u_dt.astimezone(timezone.utc)

    # Guard upper horizon so unbounded RRULEs terminate cleanly
    horizon_end = window_end
    if horizon_end is None:
        horizon_end = start_local.astimezone(timezone.utc) + timedelta(days=366)
    if until_utc is not None and until_utc < horizon_end:
        horizon_end = until_utc + timedelta(seconds=1)

    tz = start_local.tzinfo or timezone.utc
    wall_time = start_local.timetz().replace(tzinfo=None)
    base_date = start_local.date()

    byday_spec = rule.get("BYDAY")
    target_weekdays: list[int]
    if byday_spec:
        target_weekdays = sorted(
            {
                _RRULE_WEEKDAY[tok[-2:]]
                for tok in byday_spec.split(",")
                if tok[-2:] in _RRULE_WEEKDAY
            }
        )
        if not target_weekdays:
            target_weekdays = [base_date.weekday()]
    else:
        target_weekdays = [base_date.weekday()]

    occurrences: list[Interval] = []
    emitted = 0
    max_safety_iters = 5000

    def _emit_day(occ_date: date) -> bool:
        nonlocal emitted
        if is_all_day:
            occ_start = datetime.combine(occ_date, time(0, 0), tzinfo=tz)
            day_span = max(1, int(round(duration.total_seconds() / 86400.0)))
            occ_end = datetime.combine(occ_date + timedelta(days=day_span), time(0, 0), tzinfo=tz)
            s_utc = occ_start.astimezone(timezone.utc)
            e_utc = occ_end.astimezone(timezone.utc)
        else:
            occ_start = datetime.combine(occ_date, wall_time, tzinfo=tz).replace(fold=0)
            s_utc = occ_start.astimezone(timezone.utc)
            e_utc = s_utc + duration

        if until_utc is not None and s_utc > until_utc:
            return False
        if s_utc >= horizon_end:
            return False
        emitted += 1
        if max_count is not None and emitted > max_count:
            return False
        if (
            s_utc not in exdates_utc
            and e_utc > s_utc
            and (window_start is None or e_utc > window_start)
        ):
            occurrences.append(Interval(s_utc, e_utc))
        return True

    if freq == "DAILY":
        cur_date = base_date
        for _ in range(max_safety_iters):
            if not _emit_day(cur_date):
                break
            cur_date += timedelta(days=interval)
    else:
        # WEEKLY: iterate week by week anchored on Monday of base_date's week
        week_monday = base_date - timedelta(days=base_date.weekday())
        for _ in range(max_safety_iters):
            keep_going = True
            for wd in target_weekdays:
                cand_date = week_monday + timedelta(days=wd)
                if cand_date < base_date:
                    continue
                if not _emit_day(cand_date):
                    keep_going = False
                    break
            if not keep_going:
                break
            week_monday += timedelta(weeks=interval)

    return occurrences


def parse_ics_busy_blocks(
    ics_text: str,
    *,
    default_timezone: str = "UTC",
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> list[Interval]:
    """Parse VEVENT busy intervals from RFC 5545 iCalendar text.

    Skips ``STATUS:CANCELLED`` and ``TRANSP:TRANSPARENT`` events. Returns
    merged, sorted UTC ``Interval`` objects (clipped to ``[window_start, window_end)``
    when both bounds are provided).
    """
    lines = unfold_ics_lines(ics_text)
    if not any(line.upper().startswith("BEGIN:VCALENDAR") for line in lines):
        raise ICSParseError("Input does not contain a valid BEGIN:VCALENDAR header")

    busy: list[Interval] = []
    in_vevent = False
    nested_depth = 0
    event_props: dict[str, tuple[dict[str, str], str]] = {}
    exdates: list[tuple[dict[str, str], str]] = []

    def _finalize_event() -> None:
        status = event_props.get("STATUS", ({}, ""))[1].upper()
        transp = event_props.get("TRANSP", ({}, "OPAQUE"))[1].upper()
        if status == "CANCELLED" or transp == "TRANSPARENT":
            return
        if "DTSTART" not in event_props:
            return

        start_params, start_val = event_props["DTSTART"]
        start_local, is_all_day, _ = _parse_ics_datetime(start_val, start_params, default_timezone)

        if "DTEND" in event_props:
            end_params, end_val = event_props["DTEND"]
            end_local, _, _ = _parse_ics_datetime(end_val, end_params, default_timezone)
            duration = end_local.astimezone(timezone.utc) - start_local.astimezone(timezone.utc)
        elif "DURATION" in event_props:
            _, dur_val = event_props["DURATION"]
            duration = parse_ics_duration(dur_val)
        else:
            duration = timedelta(days=1) if is_all_day else timedelta(hours=1)

        if duration <= timedelta(0):
            return

        exdates_utc: set[datetime] = set()
        for ex_params, ex_val in exdates:
            for item in ex_val.split(","):
                item_clean = item.strip()
                if not item_clean:
                    continue
                ex_dt, _, _ = _parse_ics_datetime(item_clean, ex_params, default_timezone)
                exdates_utc.add(ex_dt.astimezone(timezone.utc))

        if "RRULE" in event_props:
            _, rrule_val = event_props["RRULE"]
            busy.extend(
                _expand_recurrence(
                    start_local=start_local,
                    duration=duration,
                    is_all_day=is_all_day,
                    rrule_str=rrule_val,
                    exdates_utc=exdates_utc,
                    window_start=window_start,
                    window_end=window_end,
                )
            )
        else:
            s_utc = start_local.astimezone(timezone.utc)
            e_utc = s_utc + duration
            if s_utc not in exdates_utc and e_utc > s_utc:
                busy.append(Interval(s_utc, e_utc))

    for line in lines:
        upper = line.upper()
        if upper == "BEGIN:VEVENT":
            in_vevent = True
            nested_depth = 0
            event_props = {}
            exdates = []
            continue
        if upper == "END:VEVENT":
            if in_vevent:
                _finalize_event()
            in_vevent = False
            nested_depth = 0
            continue
        if not in_vevent:
            continue
        if upper.startswith("BEGIN:"):
            nested_depth += 1
            continue
        if upper.startswith("END:"):
            nested_depth = max(0, nested_depth - 1)
            continue
        if nested_depth > 0:
            # Ignore properties inside nested VALARM or similar subcomponents
            continue

        parsed = _parse_content_line(line)
        if parsed is None:
            continue
        prop_name, params, val = parsed
        if prop_name == "EXDATE":
            exdates.append((params, val))
        else:
            event_props[prop_name] = (params, val)

    merged = merge_intervals(busy)
    if window_start is not None and window_end is not None:
        return clip_intervals(merged, window_start, window_end)
    return merged


def parse_ics_file(
    path: str | Path,
    *,
    default_timezone: str = "UTC",
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> list[Interval]:
    """Read and parse busy blocks from an ``.ics`` file on disk."""
    file_path = Path(path)
    text = file_path.read_text(encoding="utf-8")
    return parse_ics_busy_blocks(
        text,
        default_timezone=default_timezone,
        window_start=window_start,
        window_end=window_end,
    )


def _escape_ics_text(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace("\r\n", "\n")
        .replace("\n", "\\n")
        .replace(",", "\\,")
        .replace(";", "\\;")
    )


def _fold_ics_line(line: str, limit: int = 75) -> str:
    """Fold an RFC 5545 content line to <= 75 octets per line using CRLF + space."""
    encoded = line.encode("utf-8")
    if len(encoded) <= limit:
        return line
    chunks: list[str] = []
    current = ""
    current_bytes = 0
    max_bytes = limit
    for ch in line:
        ch_bytes = len(ch.encode("utf-8"))
        if current_bytes + ch_bytes > max_bytes:
            chunks.append(current)
            current = " " + ch
            current_bytes = 1 + ch_bytes
            max_bytes = limit
        else:
            current += ch
            current_bytes += ch_bytes
    if current:
        chunks.append(current)
    return "\r\n".join(chunks)


def _fmt_utc_stamp(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def generate_ics_invite(
    slot: CandidateSlot,
    participants: list[Participant] | tuple[Participant, ...],
    *,
    summary: str = "Distributed Team Sync",
    location: str = "",
    organizer: str | None = None,
    uid: str | None = None,
    dtstamp: datetime | None = None,
) -> str:
    """Generate a valid RFC 5545 VCALENDAR/VEVENT invite for a selected CandidateSlot."""
    now_utc = (dtstamp or datetime.now(timezone.utc)).astimezone(timezone.utc)
    event_uid = uid or f"{uuid.uuid4()}@tz-slot-solver"

    desc_lines = [
        (
            f"Fairness Score: {slot.fairness_score:.1f}/100 "
            f"(mean pain={slot.mean_pain:.2f}, max pain={slot.max_pain:.2f}, "
            f"gini={slot.gini_index:.2f})"
        ),
        "Participant Local Times:",
    ]
    for a in slot.assessments:
        desc_lines.append(
            f"- {a.participant} ({a.timezone}): "
            f"{a.local_start.strftime('%a %Y-%m-%d %H:%M')}-{a.local_end.strftime('%H:%M')} "
            f"{a.tz_abbr} ({a.utc_offset}) [{a.band}]"
        )
    description = "\n".join(desc_lines)

    raw_lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//tz-slot-solver//Multi-Timezone Meeting Solver//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:REQUEST",
        "BEGIN:VEVENT",
        f"UID:{event_uid}",
        f"DTSTAMP:{_fmt_utc_stamp(now_utc)}",
        f"DTSTART:{_fmt_utc_stamp(slot.start_utc)}",
        f"DTEND:{_fmt_utc_stamp(slot.end_utc)}",
        f"SUMMARY:{_escape_ics_text(summary)}",
        f"DESCRIPTION:{_escape_ics_text(description)}",
    ]
    if location:
        raw_lines.append(f"LOCATION:{_escape_ics_text(location)}")
    if organizer:
        raw_lines.append(f"ORGANIZER:mailto:{organizer}")

    for p in participants:
        role = "REQ-PARTICIPANT" if p.required else "OPT-PARTICIPANT"
        slug = re.sub(r"[^a-z0-9]+", ".", p.name.lower()).strip(".") or "participant"
        email = p.email or f"{slug}@example.invalid"
        cn = p.name.replace('"', "")
        raw_lines.append(f'ATTENDEE;CN="{cn}";ROLE={role}:mailto:{email}')

    raw_lines.extend(
        [
            "STATUS:CONFIRMED",
            "TRANSP:OPAQUE",
            "END:VEVENT",
            "END:VCALENDAR",
        ]
    )

    folded = [_fold_ics_line(line) for line in raw_lines]
    return "\r\n".join(folded) + "\r\n"
