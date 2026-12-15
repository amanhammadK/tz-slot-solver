"""Tests for exact UTC interval algebra and DST-safe working-hour expansion."""

from __future__ import annotations

from datetime import datetime, timezone

from tz_slot_solver.intervals import (
    expand_working_windows,
    intersect_all,
    merge_intervals,
    pad_intervals,
    subtract_intervals,
)
from tz_slot_solver.models import Interval, Participant, TimeRange, WorkingHours


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


def test_merge_and_pad_intervals() -> None:
    raw = [
        Interval(_utc(2026, 3, 9, 14, 0), _utc(2026, 3, 9, 15, 0)),
        Interval(_utc(2026, 3, 9, 12, 0), _utc(2026, 3, 9, 13, 0)),
        Interval(_utc(2026, 3, 9, 13, 0), _utc(2026, 3, 9, 13, 30)),
        Interval(_utc(2026, 3, 9, 14, 30), _utc(2026, 3, 9, 16, 0)),
    ]
    merged = merge_intervals(raw)
    assert merged == [
        Interval(_utc(2026, 3, 9, 12, 0), _utc(2026, 3, 9, 13, 30)),
        Interval(_utc(2026, 3, 9, 14, 0), _utc(2026, 3, 9, 16, 0)),
    ]

    # Padding by 15m bridges the 30m gap between 13:30 and 14:00
    padded = pad_intervals(merged, 15)
    assert padded == [Interval(_utc(2026, 3, 9, 11, 45), _utc(2026, 3, 9, 16, 15))]


def test_subtract_and_intersect_intervals() -> None:
    avail = [Interval(_utc(2026, 3, 9, 9, 0), _utc(2026, 3, 9, 17, 0))]
    busy = [
        Interval(_utc(2026, 3, 9, 8, 30), _utc(2026, 3, 9, 10, 0)),
        Interval(_utc(2026, 3, 9, 12, 0), _utc(2026, 3, 9, 13, 0)),
        Interval(_utc(2026, 3, 9, 16, 30), _utc(2026, 3, 9, 18, 0)),
    ]
    free = subtract_intervals(avail, busy)
    assert free == [
        Interval(_utc(2026, 3, 9, 10, 0), _utc(2026, 3, 9, 12, 0)),
        Interval(_utc(2026, 3, 9, 13, 0), _utc(2026, 3, 9, 16, 30)),
    ]

    other = [Interval(_utc(2026, 3, 9, 11, 0), _utc(2026, 3, 9, 14, 0))]
    common = intersect_all([free, other])
    assert common == [
        Interval(_utc(2026, 3, 9, 11, 0), _utc(2026, 3, 9, 12, 0)),
        Interval(_utc(2026, 3, 9, 13, 0), _utc(2026, 3, 9, 14, 0)),
    ]


def test_expand_working_windows_shifts_utc_across_dst_boundary() -> None:
    alice = Participant(
        name="Alice",
        timezone="America/Los_Angeles",
        working_hours=WorkingHours(
            core=TimeRange.parse("09:00-17:00"),
            flex=TimeRange.parse("09:00-17:00"),
        ),
    )
    # Fri Mar 6 (PST = UTC-8) through Mon Mar 9 (PDT = UTC-7); Sun Mar 8 is DST spring-forward
    windows = expand_working_windows(
        alice,
        _utc(2026, 3, 6, 0, 0),
        _utc(2026, 3, 10, 5, 0),
        use_flex=False,
    )
    assert windows == [
        # Tail of Thu Mar 5 workday (16:00-17:00 PST -> Fri Mar 6 00:00Z..01:00Z)
        Interval(_utc(2026, 3, 6, 0, 0), _utc(2026, 3, 6, 1, 0)),
        # Fri Mar 6: 09:00-17:00 PST -> 17:00Z .. Mar 7 01:00Z
        Interval(_utc(2026, 3, 6, 17, 0), _utc(2026, 3, 7, 1, 0)),
        # Mon Mar 9: 09:00-17:00 PDT -> 16:00Z .. Mar 10 00:00Z (1 hour earlier in UTC!)
        Interval(_utc(2026, 3, 9, 16, 0), _utc(2026, 3, 10, 0, 0)),
    ]


def test_expand_working_windows_custom_workdays() -> None:
    # Sun-Thu workweek (e.g., Dubai)
    omar = Participant(
        name="Omar",
        timezone="Asia/Dubai",
        working_hours=WorkingHours(
            core=TimeRange.parse("09:00-17:00"),
            flex=TimeRange.parse("09:00-17:00"),
            workdays=frozenset({6, 0, 1, 2, 3}),
        ),
    )
    # Fri 2026-03-06 (off), Sat 2026-03-07 (off), Sun 2026-03-08 (workday)
    windows = expand_working_windows(
        omar,
        _utc(2026, 3, 6, 0, 0),
        _utc(2026, 3, 9, 0, 0),
        use_flex=False,
    )
    # Sun 09:00-17:00 UTC+4 -> 05:00Z-13:00Z
    assert windows == [Interval(_utc(2026, 3, 8, 5, 0), _utc(2026, 3, 8, 13, 0))]
