"""Tests for IANA timezone resolution, Windows aliases, and DST transition detection."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from tz_slot_solver.tz import (
    _BUILTIN_RULES,
    BuiltInZoneInfo,
    TimezoneResolutionError,
    canonicalize_tz_name,
    detect_dst_transitions,
    format_utc_offset,
    resolve_timezone,
)


def test_resolve_major_iana_timezones() -> None:
    utc_ref = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)
    expected_offsets = {
        "America/Los_Angeles": "UTC-08:00",
        "Europe/London": "UTC+00:00",
        "Asia/Karachi": "UTC+05:00",
        "Asia/Kolkata": "UTC+05:30",
        "Asia/Tokyo": "UTC+09:00",
    }
    for tz_name, expected in expected_offsets.items():
        tz = resolve_timezone(tz_name)
        assert format_utc_offset(utc_ref.astimezone(tz)) == expected


def test_invalid_timezone_raises() -> None:
    with pytest.raises(TimezoneResolutionError):
        resolve_timezone("Mars/Olympus_Mons")
    with pytest.raises(TimezoneResolutionError):
        resolve_timezone("   ")


def test_windows_tzid_canonicalization() -> None:
    assert canonicalize_tz_name('"Pacific Standard Time"') == "America/Los_Angeles"
    assert canonicalize_tz_name("Pakistan Standard Time") == "Asia/Karachi"
    assert canonicalize_tz_name("Tokyo Standard Time") == "Asia/Tokyo"


def test_detect_staggered_march_2026_dst_transitions() -> None:
    start = datetime(2026, 3, 1, 0, 0, tzinfo=timezone.utc)
    end = datetime(2026, 4, 1, 0, 0, tzinfo=timezone.utc)

    la_tr = detect_dst_transitions("America/Los_Angeles", start, end)
    lon_tr = detect_dst_transitions("Europe/London", start, end)
    khi_tr = detect_dst_transitions("Asia/Karachi", start, end)
    tok_tr = detect_dst_transitions("Asia/Tokyo", start, end)

    assert len(la_tr) == 1
    # US springs forward 2nd Sunday of March 2026 -> 2026-03-08 02:00 PST = 10:00 UTC
    assert la_tr[0].transition_utc == datetime(2026, 3, 8, 10, 0, tzinfo=timezone.utc)
    assert la_tr[0].shift_minutes == 60
    assert la_tr[0].abbr_before == "PST"
    assert la_tr[0].abbr_after == "PDT"

    assert len(lon_tr) == 1
    # UK springs forward last Sunday of March 2026 -> 2026-03-29 01:00 UTC
    assert lon_tr[0].transition_utc == datetime(2026, 3, 29, 1, 0, tzinfo=timezone.utc)
    assert lon_tr[0].shift_minutes == 60
    assert lon_tr[0].abbr_before == "GMT"
    assert lon_tr[0].abbr_after == "BST"

    assert khi_tr == []
    assert tok_tr == []


def test_builtin_zoneinfo_fallback_fold_and_southern_hemisphere() -> None:
    la = BuiltInZoneInfo("America/Los_Angeles", _BUILTIN_RULES["America/Los_Angeles"])
    # Fall-back 1st Sunday of Nov 2026 -> 2026-11-01 01:30 occurs twice (PDT then PST)
    first_pass = datetime(2026, 11, 1, 1, 30, tzinfo=la, fold=0)
    second_pass = datetime(2026, 11, 1, 1, 30, tzinfo=la, fold=1)
    assert first_pass.utcoffset() == timedelta(hours=-7)
    assert second_pass.utcoffset() == timedelta(hours=-8)
    assert first_pass.astimezone(timezone.utc) == datetime(2026, 11, 1, 8, 30, tzinfo=timezone.utc)
    assert second_pass.astimezone(timezone.utc) == datetime(2026, 11, 1, 9, 30, tzinfo=timezone.utc)

    # Southern hemisphere (Sydney): DST in January (+11), STD in July (+10)
    syd = BuiltInZoneInfo("Australia/Sydney", _BUILTIN_RULES["Australia/Sydney"])
    jan = datetime(2026, 1, 15, 0, 0, tzinfo=timezone.utc).astimezone(syd)
    jul = datetime(2026, 7, 15, 0, 0, tzinfo=timezone.utc).astimezone(syd)
    assert jan.utcoffset() == timedelta(hours=11)
    assert jan.tzname() == "AEDT"
    assert jul.utcoffset() == timedelta(hours=10)
    assert jul.tzname() == "AEST"
