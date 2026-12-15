"""Tests for RFC 5545 .ics busy-block parsing, RRULE DST expansion, and invite generation."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from tz_slot_solver.ics_io import ICSParseError, generate_ics_invite, parse_ics_busy_blocks
from tz_slot_solver.models import Interval, Participant, SolveConfig
from tz_slot_solver.solver import solve_slots


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


def test_parse_ics_filters_cancelled_transparent_and_nested_valarm() -> None:
    ics = (
        "BEGIN:VCALENDAR\r\n"
        "VERSION:2.0\r\n"
        "BEGIN:VEVENT\r\n"
        "UID:1@test\r\n"
        "DTSTART:20260309T140000Z\r\n"
        "DURATION:PT1H30M\r\n"
        "SUMMARY:Architecture\r\n"
        "  Review\r\n"
        "BEGIN:VALARM\r\n"
        "ACTION:DISPLAY\r\n"
        "DURATION:PT15M\r\n"
        "TRIGGER:-PT15M\r\n"
        "END:VALARM\r\n"
        "END:VEVENT\r\n"
        "BEGIN:VEVENT\r\n"
        "UID:2@test\r\n"
        "DTSTART:20260309T160000Z\r\n"
        "DTEND:20260309T170000Z\r\n"
        "STATUS:CANCELLED\r\n"
        "END:VEVENT\r\n"
        "BEGIN:VEVENT\r\n"
        "UID:3@test\r\n"
        "DTSTART:20260309T180000Z\r\n"
        "DTEND:20260309T190000Z\r\n"
        "TRANSP:TRANSPARENT\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n"
    )
    blocks = parse_ics_busy_blocks(ics)
    # VALARM's PT15M must NOT clobber VEVENT's PT1H30M; cancelled & transparent ignored
    assert blocks == [Interval(_utc(2026, 3, 9, 14, 0), _utc(2026, 3, 9, 15, 30))]


def test_parse_ics_rrule_preserves_local_time_across_dst_and_honors_exdate() -> None:
    # 09:00 America/Los_Angeles standup spanning Fri Mar 6 (PST) -> Sun Mar 8 DST -> Tue Mar 10
    # Exclude Mon Mar 9 via EXDATE
    ics = "\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "BEGIN:VEVENT",
            "UID:standup@test",
            "DTSTART;TZID=America/Los_Angeles:20260306T090000",
            "DTEND;TZID=America/Los_Angeles:20260306T093000",
            "RRULE:FREQ=WEEKLY;BYDAY=MO,TU,FR;COUNT=4",
            "EXDATE;TZID=America/Los_Angeles:20260309T090000",
            "END:VEVENT",
            "END:VCALENDAR",
        ]
    )
    blocks = parse_ics_busy_blocks(
        ics,
        default_timezone="America/Los_Angeles",
        window_start=_utc(2026, 3, 5, 0, 0),
        window_end=_utc(2026, 3, 15, 0, 0),
    )
    assert blocks == [
        # Fri Mar 6 09:00 PST -> 17:00Z
        Interval(_utc(2026, 3, 6, 17, 0), _utc(2026, 3, 6, 17, 30)),
        # Mon Mar 9 excluded by EXDATE
        # Tue Mar 10 09:00 PDT -> 16:00Z (shifted 1h earlier in UTC!)
        Interval(_utc(2026, 3, 10, 16, 0), _utc(2026, 3, 10, 16, 30)),
        # Fri Mar 13 09:00 PDT -> 16:00Z
        Interval(_utc(2026, 3, 13, 16, 0), _utc(2026, 3, 13, 16, 30)),
    ]


def test_parse_ics_all_day_and_windows_tzid() -> None:
    ics = "\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "BEGIN:VEVENT",
            "DTSTART;VALUE=DATE:20260310",
            "DTEND;VALUE=DATE:20260311",
            "END:VEVENT",
            "BEGIN:VEVENT",
            'DTSTART;TZID="Pakistan Standard Time":20260311T140000',
            'DTEND;TZID="Pakistan Standard Time":20260311T150000',
            "END:VEVENT",
            "END:VCALENDAR",
        ]
    )
    blocks = parse_ics_busy_blocks(ics, default_timezone="Asia/Karachi")
    assert blocks == [
        # All-day Mar 10 in Karachi (UTC+5) -> Mar 9 19:00Z to Mar 10 19:00Z
        Interval(_utc(2026, 3, 9, 19, 0), _utc(2026, 3, 10, 19, 0)),
        # Mar 11 14:00-15:00 PKT -> 09:00Z-10:00Z
        Interval(_utc(2026, 3, 11, 9, 0), _utc(2026, 3, 11, 10, 0)),
    ]


def test_parse_ics_malformed_raises() -> None:
    with pytest.raises(ICSParseError):
        parse_ics_busy_blocks("NOT A CALENDAR FILE")


def test_generate_ics_invite_round_trips_cleanly() -> None:
    participants = [
        Participant(name="Alice Chen", timezone="America/Los_Angeles", email="alice@example.com"),
        Participant(name="Bilal Khan", timezone="Asia/Karachi", email="bilal@example.com"),
    ]
    cfg = SolveConfig(
        start_utc=_utc(2026, 3, 9, 0, 0),
        end_utc=_utc(2026, 3, 10, 0, 0),
        duration_minutes=60,
        allow_flex=True,
    )
    result = solve_slots(participants, cfg)
    assert result.slots
    best = result.slots[0]

    ics_text = generate_ics_invite(
        best,
        result.participants,
        summary="Quarterly Sync, Ops; Q1",
        location="https://meet.example.com/sync",
        organizer="lead@example.com",
        uid="fixed-uid@tz-slot-solver",
    )

    assert "BEGIN:VCALENDAR" in ics_text
    assert "SUMMARY:Quarterly Sync\\, Ops\\; Q1" in ics_text
    assert 'ATTENDEE;CN="Alice Chen";ROLE=REQ-PARTICIPANT:mailto:alice@example.com' in ics_text
    # Every physical line must respect RFC 5545 75-octet folding limit
    for raw_line in ics_text.split("\r\n"):
        assert len(raw_line.encode("utf-8")) <= 75

    # Round-trip back through our own parser
    reparsed = parse_ics_busy_blocks(ics_text)
    assert reparsed == [Interval(best.start_utc, best.end_utc)]
