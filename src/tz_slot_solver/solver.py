"""Multi-timezone availability intersection and fairness-ranked slot solver."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

from .intervals import (
    expand_working_windows,
    intersect_all,
    intersect_two,
    pad_intervals,
    subtract_intervals,
)
from .models import CandidateSlot, Interval, Participant, SolveConfig, SolveResult
from .scoring import score_candidate_slot
from .tz import DSTTransition, detect_dst_transitions, resolve_timezone


def _align_up_to_step(dt: datetime, step_minutes: int) -> datetime:
    """Align a UTC datetime upward to the next multiple of ``step_minutes``."""
    epoch_seconds = int(dt.timestamp())
    step_seconds = step_minutes * 60
    rem = epoch_seconds % step_seconds
    if rem == 0 and dt.microsecond == 0:
        return dt.replace(microsecond=0)
    aligned = epoch_seconds - rem + step_seconds
    return datetime.fromtimestamp(aligned, tz=timezone.utc)


def _enumerate_candidate_starts(
    common_intervals: Sequence[Interval],
    duration_minutes: int,
    step_minutes: int,
) -> list[datetime]:
    """Generate sorted unique candidate start instants fitting within ``common_intervals``."""
    duration = timedelta(minutes=duration_minutes)
    step = timedelta(minutes=step_minutes)
    starts: set[datetime] = set()

    for iv in common_intervals:
        latest_start = iv.end - duration
        if latest_start < iv.start:
            continue
        # Always include exact interval start if clean, plus step-aligned grid points
        starts.add(iv.start)
        cursor = _align_up_to_step(iv.start, step_minutes)
        while cursor <= latest_start:
            starts.add(cursor)
            cursor += step

    return sorted(starts)


def _diagnose_empty_intersection(
    required_participants: Sequence[Participant],
    free_by_participant: Sequence[list[Interval]],
    duration_minutes: int,
    config: SolveConfig,
) -> list[str]:
    """Produce actionable diagnostics when no valid candidate slot exists."""
    diagnostics: list[str] = []
    min_dur = timedelta(minutes=duration_minutes)

    for p, free in zip(required_participants, free_by_participant, strict=True):
        has_room = any((iv.end - iv.start) >= min_dur for iv in free)
        if not has_room:
            diagnostics.append(
                f"{p.name} ({p.timezone}) has no single free window of >= {duration_minutes}m "
                "in the selected range."
            )

    if not diagnostics and len(required_participants) >= 2:
        # Check pairwise overlaps to pinpoint conflicting timezone pairs
        for i in range(len(required_participants)):
            for j in range(i + 1, len(required_participants)):
                pair_overlap = intersect_two(free_by_participant[i], free_by_participant[j])
                if not any((iv.end - iv.start) >= min_dur for iv in pair_overlap):
                    p1 = required_participants[i]
                    p2 = required_participants[j]
                    diagnostics.append(
                        f"Zero >= {duration_minutes}m overlap between "
                        f"{p1.name} ({p1.timezone}) and {p2.name} ({p2.timezone})."
                    )

    if not config.allow_outside:
        diagnostics.append(
            "Tip: re-run with --allow-outside to permit stretch hours outside working/flex windows "
            "while ranking by the fairness pain-index."
        )
    if not config.allow_weekends:
        diagnostics.append(
            "Tip: re-run with --allow-weekends or widen --days "
            "if weekend availability is acceptable."
        )

    return diagnostics


def _select_distinct_slots(
    ranked: Sequence[CandidateSlot],
    top_k: int,
) -> list[CandidateSlot]:
    """Greedily pick up to ``top_k`` non-overlapping highest-ranked candidate slots."""
    picked: list[CandidateSlot] = []
    for cand in ranked:
        if any(cand.start_utc < p.end_utc and p.start_utc < cand.end_utc for p in picked):
            continue
        picked.append(cand)
        if len(picked) >= top_k:
            break
    return picked


def solve_slots(
    participants: Sequence[Participant],
    config: SolveConfig,
) -> SolveResult:
    """Solve multi-timezone availability intersection and return fairness-ranked slots."""
    if not participants:
        raise ValueError("At least one participant is required")

    # Validate all participant timezones upfront
    unique_tzs: list[str] = []
    for p in participants:
        resolve_timezone(p.timezone)
        if p.timezone not in unique_tzs:
            unique_tzs.append(p.timezone)

    # Detect DST transitions across the scheduling window (+ 24h margin for awareness)
    margin = timedelta(hours=24)
    dst_transitions: list[DSTTransition] = []
    for tz_name in unique_tzs:
        dst_transitions.extend(
            detect_dst_transitions(
                tz_name,
                config.start_utc - margin,
                config.end_utc + margin,
            )
        )
    dst_transitions.sort(key=lambda tr: (tr.transition_utc, tr.timezone))

    required_participants = [p for p in participants if p.required]
    if not required_participants:
        # If every participant is marked optional, treat all as constraining the grid
        required_participants = list(participants)

    free_lists: list[list[Interval]] = []
    for p in required_participants:
        working = expand_working_windows(
            p,
            config.start_utc,
            config.end_utc,
            use_flex=config.allow_flex,
            allow_outside=config.allow_outside,
            allow_weekends=config.allow_weekends,
        )
        padded_busy = pad_intervals(p.busy, config.buffer_minutes)
        free = subtract_intervals(working, padded_busy)
        free_lists.append(free)

    common_free = intersect_all(free_lists)
    candidate_starts = _enumerate_candidate_starts(
        common_free,
        duration_minutes=config.duration_minutes,
        step_minutes=config.step_minutes,
    )

    duration = timedelta(minutes=config.duration_minutes)
    scored: list[CandidateSlot] = [
        score_candidate_slot(
            participants=participants,
            start_utc=start,
            end_utc=start + duration,
            equity_weight=config.equity_weight,
            history_weight=config.history_weight,
            dst_transitions=dst_transitions,
        )
        for start in candidate_starts
    ]

    # Deterministic ranking: lowest composite penalty, then lowest peak pain, then earliest UTC
    scored.sort(key=lambda s: (s.penalty_index, s.max_pain, s.total_pain, s.start_utc))

    if config.distinct_only:
        top_slots = _select_distinct_slots(scored, config.top_k)
    else:
        top_slots = scored[: config.top_k]

    diagnostics: tuple[str, ...] = ()
    if not top_slots:
        diagnostics = tuple(
            _diagnose_empty_intersection(
                required_participants=required_participants,
                free_by_participant=free_lists,
                duration_minutes=config.duration_minutes,
                config=config,
            )
        )

    return SolveResult(
        config=config,
        participants=tuple(participants),
        slots=tuple(top_slots),
        total_candidates_evaluated=len(scored),
        dst_transitions=tuple(dst_transitions),
        diagnostics=diagnostics,
    )
