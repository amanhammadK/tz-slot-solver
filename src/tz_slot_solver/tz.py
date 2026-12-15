"""IANA timezone resolution and DST transition detection.

Uses the standard library ``zoneinfo.ZoneInfo`` as the primary backend.
On environments without a system tzdata database or the optional ``tzdata``
package (such as minimal Windows installations), falls back to a built-in
IANA/POSIX DST rule table covering major global timezones while still raising
``TimezoneResolutionError`` for invalid or unknown zone identifiers.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class TimezoneResolutionError(ValueError):
    """Raised when an IANA timezone identifier cannot be resolved."""


@dataclass(frozen=True, slots=True)
class DSTTransition:
    """Represents a UTC offset transition for a timezone."""

    timezone: str
    transition_utc: datetime
    offset_before: timedelta
    offset_after: timedelta
    abbr_before: str
    abbr_after: str

    @property
    def shift_minutes(self) -> int:
        return int((self.offset_after - self.offset_before).total_seconds() // 60)


@dataclass(frozen=True, slots=True)
class _DSTRule:
    """Recurring annual DST rule (modern IANA/POSIX semantics)."""

    std_offset_minutes: int
    dst_offset_minutes: int
    std_abbr: str
    dst_abbr: str
    # Transition spec: (month, week_index, weekday_mon0, hour_in_ref, ref_is_utc)
    # week_index: 1..4 for 1st..4th occurrence, -1 for last occurrence in month
    start_rule: tuple[int, int, int, int, bool] | None = None
    end_rule: tuple[int, int, int, int, bool] | None = None


def _nth_weekday_of_month(year: int, month: int, week_index: int, weekday: int) -> int:
    """Return day-of-month for the nth (1..4) or last (-1) weekday (0=Mon..6=Sun)."""
    first_wd, days_in_month = calendar.monthrange(year, month)
    if week_index > 0:
        delta = (weekday - first_wd) % 7
        day = 1 + delta + (week_index - 1) * 7
        if day > days_in_month:
            day -= 7
        return day
    last_wd = (first_wd + days_in_month - 1) % 7
    delta = (last_wd - weekday) % 7
    return days_in_month - delta


def _transition_utc(
    year: int,
    spec: tuple[int, int, int, int, bool],
    wall_offset_before_minutes: int,
) -> datetime:
    month, week_index, weekday, hour, is_utc = spec
    day = _nth_weekday_of_month(year, month, week_index, weekday)
    base = datetime(year, month, day, hour, 0, tzinfo=timezone.utc)
    if is_utc:
        return base
    return base - timedelta(minutes=wall_offset_before_minutes)


class BuiltInZoneInfo(tzinfo):
    """Pure-Python tzinfo fallback implementing modern IANA DST transitions."""

    def __init__(self, key: str, rule: _DSTRule) -> None:
        self.key = key
        self._rule = rule
        self._std_td = timedelta(minutes=rule.std_offset_minutes)
        self._dst_td = timedelta(minutes=rule.dst_offset_minutes)
        self._dst_delta = self._dst_td - self._std_td

    def __repr__(self) -> str:
        return f"BuiltInZoneInfo(key={self.key!r})"

    def __str__(self) -> str:
        return self.key

    def _is_dst_utc(self, utc_dt: datetime) -> bool:
        rule = self._rule
        if rule.start_rule is None or rule.end_rule is None:
            return False
        year = utc_dt.year
        start_utc = _transition_utc(year, rule.start_rule, rule.std_offset_minutes)
        end_utc = _transition_utc(year, rule.end_rule, rule.dst_offset_minutes)
        if start_utc < end_utc:
            # Northern hemisphere
            return start_utc <= utc_dt < end_utc
        # Southern hemisphere (DST wraps across Dec 31 / Jan 1)
        return utc_dt >= start_utc or utc_dt < end_utc

    def _is_dst_local(self, dt: datetime) -> bool:
        rule = self._rule
        if rule.start_rule is None or rule.end_rule is None:
            return False
        naive_as_utc = dt.replace(tzinfo=timezone.utc)
        # Candidate UTC instants if this wall time were in STD vs DST
        utc_if_std = naive_as_utc - self._std_td
        utc_if_dst = naive_as_utc - self._dst_td
        std_valid = not self._is_dst_utc(utc_if_std)
        dst_valid = self._is_dst_utc(utc_if_dst)
        if std_valid and dst_valid:
            # Fall-back overlap: fold=0 is first occurrence (DST), fold=1 is second (STD)
            return dt.fold == 0
        if dst_valid:
            return True
        if std_valid:
            return False
        # Spring-forward gap: treat fold=0 as pre-transition STD, fold=1 as DST
        return dt.fold == 1

    def utcoffset(self, dt: datetime | None) -> timedelta | None:
        if dt is None:
            return None
        return self._dst_td if self._is_dst_local(dt) else self._std_td

    def dst(self, dt: datetime | None) -> timedelta | None:
        if dt is None:
            return None
        return self._dst_delta if self._is_dst_local(dt) else timedelta(0)

    def tzname(self, dt: datetime | None) -> str | None:
        if dt is None:
            return self._rule.std_abbr
        return self._rule.dst_abbr if self._is_dst_local(dt) else self._rule.std_abbr

    def fromutc(self, dt: datetime) -> datetime:
        if dt.tzinfo is not self:
            raise ValueError("fromutc: dt.tzinfo is not self")
        utc_dt = dt.replace(tzinfo=timezone.utc)
        in_dst = self._is_dst_utc(utc_dt)
        offset = self._dst_td if in_dst else self._std_td
        local = (utc_dt + offset).replace(tzinfo=self)
        # Set fold=1 when mapping into the second pass of a fall-back overlap
        if not in_dst and self._dst_delta > timedelta(0):
            earlier_utc = utc_dt - self._dst_delta
            if self._is_dst_utc(earlier_utc):
                local = local.replace(fold=1)
        return local


# Common DST transition templates
_US_START = (3, 2, 6, 2, False)  # 2nd Sunday of March at 02:00 local
_US_END = (11, 1, 6, 2, False)  # 1st Sunday of November at 02:00 local
_EU_START = (3, -1, 6, 1, True)  # Last Sunday of March at 01:00 UTC
_EU_END = (10, -1, 6, 1, True)  # Last Sunday of October at 01:00 UTC
_AU_START = (10, 1, 6, 2, False)  # 1st Sunday of October at 02:00 local
_AU_END = (4, 1, 6, 3, False)  # 1st Sunday of April at 03:00 local
_NZ_START = (9, -1, 6, 2, False)  # Last Sunday of September at 02:00 local
_NZ_END = (4, 1, 6, 3, False)  # 1st Sunday of April at 03:00 local


def _fixed(minutes: int, abbr: str) -> _DSTRule:
    return _DSTRule(minutes, minutes, abbr, abbr)


def _us(std_minutes: int, std_abbr: str, dst_abbr: str) -> _DSTRule:
    return _DSTRule(std_minutes, std_minutes + 60, std_abbr, dst_abbr, _US_START, _US_END)


def _eu(std_minutes: int, std_abbr: str, dst_abbr: str) -> _DSTRule:
    return _DSTRule(std_minutes, std_minutes + 60, std_abbr, dst_abbr, _EU_START, _EU_END)


_BUILTIN_RULES: dict[str, _DSTRule] = {
    # UTC
    "UTC": _fixed(0, "UTC"),
    "Etc/UTC": _fixed(0, "UTC"),
    "Etc/GMT": _fixed(0, "GMT"),
    "GMT": _fixed(0, "GMT"),
    # Americas
    "Pacific/Honolulu": _fixed(-600, "HST"),
    "America/Anchorage": _us(-540, "AKST", "AKDT"),
    "America/Los_Angeles": _us(-480, "PST", "PDT"),
    "America/Vancouver": _us(-480, "PST", "PDT"),
    "America/Tijuana": _us(-480, "PST", "PDT"),
    "America/Denver": _us(-420, "MST", "MDT"),
    "America/Edmonton": _us(-420, "MST", "MDT"),
    "America/Phoenix": _fixed(-420, "MST"),
    "America/Chicago": _us(-360, "CST", "CDT"),
    "America/Winnipeg": _us(-360, "CST", "CDT"),
    "America/Mexico_City": _fixed(-360, "CST"),
    "America/New_York": _us(-300, "EST", "EDT"),
    "America/Toronto": _us(-300, "EST", "EDT"),
    "America/Detroit": _us(-300, "EST", "EDT"),
    "America/Bogota": _fixed(-300, "-05"),
    "America/Lima": _fixed(-300, "-05"),
    "America/Halifax": _us(-240, "AST", "ADT"),
    "America/St_Johns": _us(-210, "NST", "NDT"),
    "America/Sao_Paulo": _fixed(-180, "-03"),
    "America/Argentina/Buenos_Aires": _fixed(-180, "-03"),
    # Europe & Africa
    "Atlantic/Reykjavik": _fixed(0, "GMT"),
    "Europe/London": _eu(0, "GMT", "BST"),
    "Europe/Dublin": _eu(0, "GMT", "IST"),
    "Europe/Lisbon": _eu(0, "WET", "WEST"),
    "Europe/Paris": _eu(60, "CET", "CEST"),
    "Europe/Berlin": _eu(60, "CET", "CEST"),
    "Europe/Amsterdam": _eu(60, "CET", "CEST"),
    "Europe/Brussels": _eu(60, "CET", "CEST"),
    "Europe/Madrid": _eu(60, "CET", "CEST"),
    "Europe/Rome": _eu(60, "CET", "CEST"),
    "Europe/Zurich": _eu(60, "CET", "CEST"),
    "Europe/Vienna": _eu(60, "CET", "CEST"),
    "Europe/Stockholm": _eu(60, "CET", "CEST"),
    "Europe/Oslo": _eu(60, "CET", "CEST"),
    "Europe/Copenhagen": _eu(60, "CET", "CEST"),
    "Europe/Warsaw": _eu(60, "CET", "CEST"),
    "Europe/Prague": _eu(60, "CET", "CEST"),
    "Europe/Athens": _eu(120, "EET", "EEST"),
    "Europe/Helsinki": _eu(120, "EET", "EEST"),
    "Europe/Bucharest": _eu(120, "EET", "EEST"),
    "Europe/Kyiv": _eu(120, "EET", "EEST"),
    "Europe/Istanbul": _fixed(180, "+03"),
    "Europe/Moscow": _fixed(180, "MSK"),
    "Africa/Lagos": _fixed(60, "WAT"),
    "Africa/Johannesburg": _fixed(120, "SAST"),
    "Africa/Cairo": _fixed(120, "EET"),
    "Africa/Nairobi": _fixed(180, "EAT"),
    # Middle East & Asia
    "Asia/Riyadh": _fixed(180, "+03"),
    "Asia/Dubai": _fixed(240, "+04"),
    "Asia/Karachi": _fixed(300, "PKT"),
    "Asia/Tashkent": _fixed(300, "+05"),
    "Asia/Kolkata": _fixed(330, "IST"),
    "Asia/Calcutta": _fixed(330, "IST"),
    "Asia/Kathmandu": _fixed(345, "+0545"),
    "Asia/Dhaka": _fixed(360, "+06"),
    "Asia/Bangkok": _fixed(420, "+07"),
    "Asia/Jakarta": _fixed(420, "WIB"),
    "Asia/Ho_Chi_Minh": _fixed(420, "+07"),
    "Asia/Singapore": _fixed(480, "+08"),
    "Asia/Shanghai": _fixed(480, "CST"),
    "Asia/Hong_Kong": _fixed(480, "HKT"),
    "Asia/Taipei": _fixed(480, "CST"),
    "Asia/Manila": _fixed(480, "PST"),
    "Asia/Kuala_Lumpur": _fixed(480, "+08"),
    "Asia/Seoul": _fixed(540, "KST"),
    "Asia/Tokyo": _fixed(540, "JST"),
    # Oceania
    "Australia/Perth": _fixed(480, "AWST"),
    "Australia/Brisbane": _fixed(600, "AEST"),
    "Australia/Adelaide": _DSTRule(570, 630, "ACST", "ACDT", _AU_START, _AU_END),
    "Australia/Sydney": _DSTRule(600, 660, "AEST", "AEDT", _AU_START, _AU_END),
    "Australia/Melbourne": _DSTRule(600, 660, "AEST", "AEDT", _AU_START, _AU_END),
    "Pacific/Auckland": _DSTRule(720, 780, "NZST", "NZDT", _NZ_START, _NZ_END),
}

# Common Windows/Outlook TZID strings encountered in exported .ics files
WINDOWS_TZ_ALIASES: dict[str, str] = {
    "Pacific Standard Time": "America/Los_Angeles",
    "Mountain Standard Time": "America/Denver",
    "US Mountain Standard Time": "America/Phoenix",
    "Central Standard Time": "America/Chicago",
    "Eastern Standard Time": "America/New_York",
    "GMT Standard Time": "Europe/London",
    "Greenwich Standard Time": "UTC",
    "W. Europe Standard Time": "Europe/Berlin",
    "Romance Standard Time": "Europe/Paris",
    "Central European Standard Time": "Europe/Warsaw",
    "GTB Standard Time": "Europe/Athens",
    "Turkey Standard Time": "Europe/Istanbul",
    "Arabian Standard Time": "Asia/Dubai",
    "Pakistan Standard Time": "Asia/Karachi",
    "India Standard Time": "Asia/Kolkata",
    "Singapore Standard Time": "Asia/Singapore",
    "China Standard Time": "Asia/Shanghai",
    "Korea Standard Time": "Asia/Seoul",
    "Tokyo Standard Time": "Asia/Tokyo",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "New Zealand Standard Time": "Pacific/Auckland",
    "UTC": "UTC",
}

_CACHE: dict[str, tzinfo] = {}


def canonicalize_tz_name(name: str) -> str:
    """Normalize common Windows TZIDs or surrounding quotes to an IANA name."""
    cleaned = name.strip().strip('"').strip("'")
    if cleaned.startswith("/"):
        # Handle TZIDs like /mozilla.org/20050126_1/America/New_York
        parts = [p for p in cleaned.split("/") if p]
        if len(parts) >= 2:
            candidate = "/".join(parts[-2:])
            if candidate in _BUILTIN_RULES:
                cleaned = candidate
    return WINDOWS_TZ_ALIASES.get(cleaned, cleaned)


def resolve_timezone(name: str) -> tzinfo:
    """Resolve an IANA timezone name to a tzinfo object.

    Prefers ``zoneinfo.ZoneInfo``. Falls back to ``BuiltInZoneInfo`` only if
    the system has no tzdata available for a known IANA timezone.
    """
    canonical = canonicalize_tz_name(name)
    if not canonical:
        raise TimezoneResolutionError("Timezone name must not be empty.")
    if canonical in _CACHE:
        return _CACHE[canonical]

    try:
        tz: tzinfo = ZoneInfo(canonical)
        _CACHE[canonical] = tz
        return tz
    except (ZoneInfoNotFoundError, KeyError, ValueError) as exc:
        if canonical in _BUILTIN_RULES:
            tz = BuiltInZoneInfo(canonical, _BUILTIN_RULES[canonical])
            _CACHE[canonical] = tz
            return tz
        raise TimezoneResolutionError(f"Unknown or unavailable IANA timezone: {name!r}") from exc


def format_utc_offset(dt: datetime) -> str:
    """Format a timezone-aware datetime's UTC offset as e.g. 'UTC-07:00' or 'UTC+05:30'."""
    offset = dt.utcoffset()
    if offset is None:
        return "UTC+00:00"
    total_minutes = int(offset.total_seconds() // 60)
    sign = "+" if total_minutes >= 0 else "-"
    abs_min = abs(total_minutes)
    hours, minutes = divmod(abs_min, 60)
    return f"UTC{sign}{hours:02d}:{minutes:02d}"


def detect_dst_transitions(
    tz_name: str,
    start_utc: datetime,
    end_utc: datetime,
) -> list[DSTTransition]:
    """Detect all UTC offset changes for ``tz_name`` inside ``[start_utc, end_utc]``."""
    if start_utc.tzinfo is None or end_utc.tzinfo is None:
        raise ValueError("start_utc and end_utc must be timezone-aware")
    start = start_utc.astimezone(timezone.utc)
    end = end_utc.astimezone(timezone.utc)
    if end <= start:
        return []

    tz = resolve_timezone(tz_name)
    transitions: list[DSTTransition] = []

    step = timedelta(hours=1)
    cursor = start
    prev_local = cursor.astimezone(tz)
    prev_off = prev_local.utcoffset() or timedelta(0)

    while cursor < end:
        nxt = min(cursor + step, end)
        nxt_local = nxt.astimezone(tz)
        nxt_off = nxt_local.utcoffset() or timedelta(0)
        if nxt_off != prev_off:
            # Binary search down to minute precision
            lo = cursor
            hi = nxt
            while (hi - lo) > timedelta(minutes=1):
                mid = lo + (hi - lo) // 2
                mid_off = mid.astimezone(tz).utcoffset() or timedelta(0)
                if mid_off == prev_off:
                    lo = mid
                else:
                    hi = mid
            before_local = lo.astimezone(tz)
            after_local = hi.astimezone(tz)
            transitions.append(
                DSTTransition(
                    timezone=canonicalize_tz_name(tz_name),
                    transition_utc=hi,
                    offset_before=prev_off,
                    offset_after=nxt_off,
                    abbr_before=before_local.tzname() or format_utc_offset(before_local),
                    abbr_after=after_local.tzname() or format_utc_offset(after_local),
                )
            )
        cursor = nxt
        prev_off = nxt_off

    return transitions
