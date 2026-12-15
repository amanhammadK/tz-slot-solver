"""Exact UTC interval algebra and DST-safe local working-hour expansion."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date, datetime, time, timedelta, timezone

from .models import Interval, Participant, TimeRange
from .tz import resolve_timezone


def merge_intervals(intervals: Iterable[Interval]) -> list[Interval]:
    """Merge overlapping or adjacent UTC intervals into sorted disjoint intervals."""
    ordered = sorted(intervals, key=lambda iv: (iv.start, iv.end))
    if not ordered:
        return []
    merged: list[Interval] = [ordered[0]]
    for current in ordered[1:]:
        last = merged[-1]
        if current.start <= last.end:
            if current.end > last.end:
                merged[-1] = Interval(last.start, current.end)
        else:
            merged.append(current)
    return merged


def pad_intervals(intervals: Iterable[Interval], buffer_minutes: int) -> list[Interval]:
    """Expand each busy interval by ``buffer_minutes`` on both sides and merge."""
    if buffer_minutes <= 0:
        return merge_intervals(intervals)
    delta = timedelta(minutes=buffer_minutes)
    expanded = [Interval(iv.start - delta, iv.end + delta) for iv in intervals]
    return merge_intervals(expanded)


def clip_intervals(
    intervals: Iterable[Interval],
    bound_start: datetime,
    bound_end: datetime,
) -> list[Interval]:
    """Clip intervals to ``[bound_start, bound_end)``."""
    b_start = bound_start.astimezone(timezone.utc)
    b_end = bound_end.astimezone(timezone.utc)
    clipped: list[Interval] = []
    for iv in intervals:
        s = max(iv.start, b_start)
        e = min(iv.end, b_end)
        if e > s:
            clipped.append(Interval(s, e))
    return merge_intervals(clipped)


def subtract_intervals(
    available: Iterable[Interval],
    busy: Iterable[Interval],
) -> list[Interval]:
    """Return available intervals with all busy intervals removed."""
    avail_list = merge_intervals(available)
    busy_list = merge_intervals(busy)
    if not avail_list:
        return []
    if not busy_list:
        return avail_list

    result: list[Interval] = []
    busy_idx = 0
    num_busy = len(busy_list)

    for av in avail_list:
        cursor = av.start
        while busy_idx < num_busy and busy_list[busy_idx].end <= cursor:
            busy_idx += 1
        probe = busy_idx
        while probe < num_busy and busy_list[probe].start < av.end:
            b = busy_list[probe]
            if b.start > cursor:
                result.append(Interval(cursor, min(b.start, av.end)))
            if b.end > cursor:
                cursor = b.end
            if cursor >= av.end:
                break
            probe += 1
        if cursor < av.end:
            result.append(Interval(cursor, av.end))

    return result


def intersect_two(left: Sequence[Interval], right: Sequence[Interval]) -> list[Interval]:
    """Intersect two sorted disjoint interval lists in O(N + M)."""
    out: list[Interval] = []
    i = 0
    j = 0
    while i < len(left) and j < len(right):
        a = left[i]
        b = right[j]
        start = max(a.start, b.start)
        end = min(a.end, b.end)
        if end > start:
            out.append(Interval(start, end))
        if a.end < b.end:
            i += 1
        else:
            j += 1
    return out


def intersect_all(interval_lists: Sequence[Sequence[Interval]]) -> list[Interval]:
    """Compute exact intersection across all interval lists."""
    if not interval_lists:
        return []
    current = merge_intervals(interval_lists[0])
    for nxt in interval_lists[1:]:
        if not current:
            return []
        current = intersect_two(current, merge_intervals(nxt))
    return current


def _local_boundary_to_utc(local_day: date, minute_of_day: int, tz) -> datetime:
    """Convert a local wall-clock date + minute (0..1440) to UTC cleanly across DST."""
    if minute_of_day == 1440:
        next_day = local_day + timedelta(days=1)
        local_dt = datetime.combine(next_day, time(0, 0), tzinfo=tz)
        return local_dt.astimezone(timezone.utc)
    hours, minutes = divmod(minute_of_day, 60)
    local_dt = datetime.combine(local_day, time(hours, minutes), tzinfo=tz).replace(fold=0)
    return local_dt.astimezone(timezone.utc)


def expand_working_windows(
    participant: Participant,
    start_utc: datetime,
    end_utc: datetime,
    *,
    use_flex: bool = True,
    allow_outside: bool = False,
    allow_weekends: bool = False,
) -> list[Interval]:
    """Expand a participant's local availability into UTC intervals over ``[start_utc, end_utc)``.

    Properly accounts for DST transitions (23-hour spring-forward days and
    25-hour fall-back days) by anchoring each calendar day in the participant's
    IANA timezone before converting endpoints to UTC.
    """
    win_start = start_utc.astimezone(timezone.utc)
    win_end = end_utc.astimezone(timezone.utc)
    if win_end <= win_start:
        return []

    tz = resolve_timezone(participant.timezone)
    local_start_date = (win_start - timedelta(days=1)).astimezone(tz).date()
    local_end_date = (win_end + timedelta(days=1)).astimezone(tz).date()

    wh = participant.working_hours
    if allow_outside:
        daily_range = TimeRange(0, 1440)
    elif use_flex:
        daily_range = wh.flex
    else:
        daily_range = wh.core

    raw: list[Interval] = []
    current_day = local_start_date
    while current_day <= local_end_date:
        if allow_weekends or current_day.weekday() in wh.workdays:
            s_utc = _local_boundary_to_utc(current_day, daily_range.start_minute, tz)
            e_utc = _local_boundary_to_utc(current_day, daily_range.end_minute, tz)
            # Guard against extreme spring-forward anomalies where e_utc <= s_utc
            if e_utc > s_utc:
                raw.append(Interval(s_utc, e_utc))
        current_day += timedelta(days=1)

    return clip_intervals(raw, win_start, win_end)
