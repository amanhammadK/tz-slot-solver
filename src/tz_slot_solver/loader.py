"""Configuration loaders for JSON team specs and compact CLI participant arguments."""

from __future__ import annotations

import json
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any

from .ics_io import ICSParseError, parse_ics_file
from .intervals import merge_intervals
from .models import (
    DEFAULT_WORKDAYS,
    WEEKDAY_MAP,
    Interval,
    Participant,
    TimeRange,
    WorkingHours,
)
from .tz import TimezoneResolutionError, canonicalize_tz_name, resolve_timezone


class ConfigError(ValueError):
    """Raised when team configuration JSON or CLI participant specs are invalid."""


def parse_iso_datetime(
    value: str, *, default_tz_name: str = "UTC", end_of_day: bool = False
) -> datetime:
    """Parse an ISO-8601 date ('YYYY-MM-DD') or datetime string into UTC."""
    text = value.strip()
    if not text:
        raise ConfigError("Datetime string must not be empty")

    # Date-only format YYYY-MM-DD
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        try:
            d = date.fromisoformat(text)
        except ValueError as exc:
            raise ConfigError(f"Invalid ISO date: {value!r}") from exc
        tz = resolve_timezone(default_tz_name)
        if end_of_day:
            dt = datetime.combine(d, time(23, 59, 59), tzinfo=tz)
        else:
            dt = datetime.combine(d, time(0, 0), tzinfo=tz)
        return dt.astimezone(timezone.utc)

    normalized = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise ConfigError(f"Invalid ISO-8601 datetime: {value!r}") from exc

    if dt.tzinfo is None:
        tz = resolve_timezone(default_tz_name)
        dt = dt.replace(tzinfo=tz)
    return dt.astimezone(timezone.utc)


def _parse_workdays(raw: Any) -> frozenset[int]:
    if raw is None:
        return DEFAULT_WORKDAYS
    if not isinstance(raw, list) or not raw:
        raise ConfigError("'workdays' must be a non-empty list of weekday names or 0..6 integers")
    days: set[int] = set()
    for item in raw:
        if isinstance(item, int) and 0 <= item <= 6:
            days.add(item)
        elif isinstance(item, str) and item.strip().lower() in WEEKDAY_MAP:
            days.add(WEEKDAY_MAP[item.strip().lower()])
        else:
            raise ConfigError(f"Invalid workday entry: {item!r}")
    return frozenset(days)


def _parse_working_hours(raw: dict[str, Any] | None) -> WorkingHours:
    if raw is None:
        return WorkingHours()
    if not isinstance(raw, dict):
        raise ConfigError("'working_hours' must be an object")

    core_str = raw.get("core", "09:00-17:00")
    try:
        core = TimeRange.parse(str(core_str))
    except ValueError as exc:
        raise ConfigError(f"Invalid core working hours: {exc}") from exc

    if "flex" in raw and raw["flex"] is not None:
        try:
            flex = TimeRange.parse(str(raw["flex"]))
        except ValueError as exc:
            raise ConfigError(f"Invalid flex working hours: {exc}") from exc
    else:
        # Default flex widens core by 2h early / 4h late, clamped to [00:00, 24:00]
        flex = TimeRange(max(0, core.start_minute - 120), min(1440, core.end_minute + 240))

    avoid_lunch: TimeRange | None = None
    if raw.get("avoid_lunch"):
        try:
            avoid_lunch = TimeRange.parse(str(raw["avoid_lunch"]))
        except ValueError as exc:
            raise ConfigError(f"Invalid avoid_lunch range: {exc}") from exc

    workdays = _parse_workdays(raw.get("workdays"))
    try:
        return WorkingHours(core=core, flex=flex, workdays=workdays, avoid_lunch=avoid_lunch)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


def _parse_busy_entries(
    raw_busy: Any,
    participant_tz: str,
) -> list[Interval]:
    if raw_busy is None:
        return []
    if not isinstance(raw_busy, list):
        raise ConfigError("'busy' must be a list of {start, end} objects or [start, end] pairs")
    intervals: list[Interval] = []
    for entry in raw_busy:
        if isinstance(entry, dict):
            if "start" not in entry or "end" not in entry:
                raise ConfigError("Busy block object must have 'start' and 'end' keys")
            s_raw, e_raw = entry["start"], entry["end"]
        elif isinstance(entry, list) and len(entry) == 2:
            s_raw, e_raw = entry[0], entry[1]
        else:
            raise ConfigError(f"Invalid busy block entry: {entry!r}")

        start_utc = parse_iso_datetime(str(s_raw), default_tz_name=participant_tz)
        end_utc = parse_iso_datetime(str(e_raw), default_tz_name=participant_tz)
        if end_utc <= start_utc:
            raise ConfigError(f"Busy block end ({e_raw}) must be after start ({s_raw})")
        intervals.append(Interval(start_utc, end_utc))
    return intervals


def load_team_config(
    config_path: str | Path,
    *,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> list[Participant]:
    """Load participants (working hours + JSON/ICS busy blocks) from a JSON config file."""
    path = Path(config_path)
    if not path.exists():
        raise ConfigError(f"Config file not found: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Malformed JSON in {path}: {exc}") from exc

    if isinstance(payload, list):
        raw_participants = payload
    elif isinstance(payload, dict) and "participants" in payload:
        raw_participants = payload["participants"]
    else:
        raise ConfigError("Config JSON must be a list or an object containing 'participants'")

    if not isinstance(raw_participants, list) or not raw_participants:
        raise ConfigError("'participants' must be a non-empty list")

    base_dir = path.parent
    participants: list[Participant] = []

    for idx, item in enumerate(raw_participants):
        if not isinstance(item, dict):
            raise ConfigError(f"Participant #{idx + 1} must be a JSON object")
        name = str(item.get("name", "")).strip()
        if not name:
            raise ConfigError(f"Participant #{idx + 1} is missing a non-empty 'name'")
        tz_raw = str(item.get("timezone", "")).strip()
        if not tz_raw:
            raise ConfigError(f"Participant '{name}' is missing 'timezone'")
        try:
            canonical_tz = canonicalize_tz_name(tz_raw)
            resolve_timezone(canonical_tz)
        except TimezoneResolutionError as exc:
            raise ConfigError(f"Participant '{name}': {exc}") from exc

        # Support either nested working_hours or flat core/flex/workdays keys
        wh_raw = item.get("working_hours")
        if wh_raw is None and any(k in item for k in ("core", "flex", "workdays", "avoid_lunch")):
            wh_raw = {k: item[k] for k in ("core", "flex", "workdays", "avoid_lunch") if k in item}
        wh = _parse_working_hours(wh_raw)

        busy_blocks = _parse_busy_entries(item.get("busy"), canonical_tz)

        # Load one or more .ics files attached to this participant
        ics_refs: list[str] = []
        if item.get("ics"):
            ics_refs.append(str(item["ics"]))
        if item.get("ics_files"):
            if not isinstance(item["ics_files"], list):
                raise ConfigError(f"Participant '{name}': 'ics_files' must be a list of file paths")
            ics_refs.extend(str(p) for p in item["ics_files"])

        for ref in ics_refs:
            ics_path = Path(ref)
            if not ics_path.is_absolute():
                candidate = base_dir / ics_path
                ics_path = candidate if candidate.exists() else ics_path
            if not ics_path.exists():
                raise ConfigError(f"Participant '{name}': ICS file not found: {ref}")
            try:
                busy_blocks.extend(
                    parse_ics_file(
                        ics_path,
                        default_timezone=canonical_tz,
                        window_start=window_start,
                        window_end=window_end,
                    )
                )
            except ICSParseError as exc:
                raise ConfigError(f"Participant '{name}': failed parsing ICS {ref}: {exc}") from exc

        try:
            weight = float(item.get("weight", 1.0))
            history_pain = float(item.get("history_pain", 0.0))
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"Participant '{name}': invalid numeric weight/history_pain") from exc

        required = bool(item.get("required", True))
        email = str(item["email"]).strip() if item.get("email") else None

        try:
            participants.append(
                Participant(
                    name=name,
                    timezone=canonical_tz,
                    working_hours=wh,
                    busy=tuple(merge_intervals(busy_blocks)),
                    weight=weight,
                    required=required,
                    history_pain=history_pain,
                    email=email,
                )
            )
        except ValueError as exc:
            raise ConfigError(f"Participant '{name}': {exc}") from exc

    return participants


def parse_participant_spec(spec: str) -> Participant:
    """Parse a compact CLI participant flag.

    Supported formats:
      - ``Name=IANA/Timezone`` (defaults to core 09:00-17:00, flex 07:00-21:00)
      - ``Name=IANA/Timezone@09:00-17:00``
      - ``Name=IANA/Timezone@09:00-17:00|07:00-20:00`` (core|flex)
    """
    if "=" not in spec:
        raise ConfigError(
            f"Invalid participant spec {spec!r}; "
            "expected 'Name=Timezone' or 'Name=Timezone@HH:MM-HH:MM'"
        )
    name, rest = spec.split("=", 1)
    name = name.strip()
    if not name:
        raise ConfigError(f"Participant name missing in spec {spec!r}")

    if "@" in rest:
        tz_part, hours_part = rest.split("@", 1)
    else:
        tz_part, hours_part = rest, ""

    canonical_tz = canonicalize_tz_name(tz_part.strip())
    try:
        resolve_timezone(canonical_tz)
    except TimezoneResolutionError as exc:
        raise ConfigError(f"Participant '{name}': {exc}") from exc

    if not hours_part.strip():
        wh = WorkingHours()
    elif "|" in hours_part:
        core_str, flex_str = hours_part.split("|", 1)
        try:
            wh = WorkingHours(core=TimeRange.parse(core_str), flex=TimeRange.parse(flex_str))
        except ValueError as exc:
            raise ConfigError(f"Participant '{name}': {exc}") from exc
    else:
        try:
            core = TimeRange.parse(hours_part)
            flex = TimeRange(max(0, core.start_minute - 120), min(1440, core.end_minute + 240))
            wh = WorkingHours(core=core, flex=flex)
        except ValueError as exc:
            raise ConfigError(f"Participant '{name}': {exc}") from exc

    return Participant(name=name, timezone=canonical_tz, working_hours=wh)


def attach_ics_to_participants(
    participants: list[Participant],
    ics_bindings: list[str],
    *,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> list[Participant]:
    """Attach CLI ``--ics Name=path/to/cal.ics`` busy blocks to existing participants."""
    if not ics_bindings:
        return participants
    by_name = {p.name.lower(): idx for idx, p in enumerate(participants)}
    updated = list(participants)

    for binding in ics_bindings:
        if "=" not in binding:
            raise ConfigError(f"Invalid --ics argument {binding!r}; expected 'Name=path.ics'")
        name, path_str = binding.split("=", 1)
        key = name.strip().lower()
        if key not in by_name:
            raise ConfigError(f"--ics references unknown participant {name!r}")
        ics_path = Path(path_str.strip())
        if not ics_path.exists():
            raise ConfigError(f"ICS file not found: {ics_path}")

        idx = by_name[key]
        p = updated[idx]
        try:
            new_busy = parse_ics_file(
                ics_path,
                default_timezone=p.timezone,
                window_start=window_start,
                window_end=window_end,
            )
        except ICSParseError as exc:
            raise ConfigError(f"Failed parsing ICS {ics_path}: {exc}") from exc

        merged = tuple(merge_intervals(list(p.busy) + new_busy))
        updated[idx] = Participant(
            name=p.name,
            timezone=p.timezone,
            working_hours=p.working_hours,
            busy=merged,
            weight=p.weight,
            required=p.required,
            history_pain=p.history_pain,
            email=p.email,
        )

    return updated
