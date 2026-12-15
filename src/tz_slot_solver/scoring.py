"""Fairness-weighted pain-index scoring model for distributed-team meeting slots.

The scoring objective penalizes uncomfortable early/late local hours smoothly
and superlinearly, then adds an explicit equity term (minimax + spread) so that
spreading mild inconvenience evenly across regions beats repeatedly punishing
one timezone with extreme hours.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import datetime, timedelta

from .models import (
    CandidateSlot,
    PainBand,
    Participant,
    ParticipantSlotAssessment,
    WorkingHours,
)
from .tz import DSTTransition, format_utc_offset, resolve_timezone


def minute_pain_and_band(
    local_dt: datetime,
    wh: WorkingHours,
) -> tuple[float, PainBand]:
    """Evaluate instantaneous local pain rate and band for a single local timestamp."""
    minute_of_day = local_dt.hour * 60 + local_dt.minute + local_dt.second / 60.0
    is_workday = local_dt.weekday() in wh.workdays

    core_start = wh.core.start_minute
    core_end = wh.core.end_minute
    flex_start = wh.flex.start_minute
    flex_end = wh.flex.end_minute

    if core_start <= minute_of_day < core_end:
        dist_hours = 0.0
        flex_margin_hours = 0.0
        beyond_flex_hours = 0.0
        band: PainBand = "core"
    elif minute_of_day < core_start:
        dist_hours = (core_start - minute_of_day) / 60.0
        flex_margin_hours = (core_start - flex_start) / 60.0
        if minute_of_day >= flex_start:
            beyond_flex_hours = 0.0
            band = "early_flex"
        else:
            beyond_flex_hours = (flex_start - minute_of_day) / 60.0
            band = "outside"
    else:
        dist_hours = (minute_of_day - core_end) / 60.0
        flex_margin_hours = (flex_end - core_end) / 60.0
        if minute_of_day < flex_end:
            beyond_flex_hours = 0.0
            band = "late_flex"
        else:
            beyond_flex_hours = (minute_of_day - flex_end) / 60.0
            band = "outside"

    if not is_workday:
        weekend_pain = 6.0 + 1.0 * dist_hours + 0.5 * (dist_hours**2)
        return weekend_pain, "weekend"

    if band == "core":
        if (
            wh.avoid_lunch is not None
            and wh.avoid_lunch.start_minute <= minute_of_day < wh.avoid_lunch.end_minute
        ):
            return 0.35, "core"
        return 0.0, "core"

    if band in ("early_flex", "late_flex"):
        # Calibrate pain against each side's declared flex headroom so reaching the
        # early or late edge of flex incurs equal discomfort (3.0)
        ratio = dist_hours / max(flex_margin_hours, 0.25)
        pain = 1.5 * ratio + 1.5 * (ratio**2)
        return pain, band

    # Outside declared flex window: base flex-edge pain + steep quadratic sleep penalty
    edge_pain = 3.0 if flex_margin_hours > 0 else 0.0
    pain = edge_pain + 3.0 * beyond_flex_hours + 1.5 * (beyond_flex_hours**2)
    return pain, band


def assess_participant_slot(
    participant: Participant,
    start_utc: datetime,
    end_utc: datetime,
    *,
    history_weight: float = 0.25,
    sample_step_minutes: int = 5,
) -> ParticipantSlotAssessment:
    """Assess local times, comfort band, and integrated pain for one participant."""
    tz = resolve_timezone(participant.timezone)
    local_start = start_utc.astimezone(tz)
    local_end = end_utc.astimezone(tz)
    tz_abbr = local_start.tzname() or format_utc_offset(local_start)
    utc_offset = format_utc_offset(local_start)

    total_minutes = max(1, int(round((end_utc - start_utc).total_seconds() / 60.0)))
    step = min(sample_step_minutes, total_minutes)
    num_samples = max(1, total_minutes // step)

    pains: list[float] = []
    worst_band: PainBand = "core"
    band_severity: dict[PainBand, int] = {
        "core": 0,
        "early_flex": 1,
        "late_flex": 1,
        "outside": 2,
        "weekend": 3,
    }

    for idx in range(num_samples):
        # Sample midpoint of each sub-slice in UTC, then convert to local tz (DST-safe)
        offset_min = (idx + 0.5) * (total_minutes / num_samples)
        sample_local = (start_utc + timedelta(minutes=offset_min)).astimezone(tz)
        p, band = minute_pain_and_band(sample_local, participant.working_hours)
        pains.append(p)
        if band_severity[band] > band_severity[worst_band]:
            worst_band = band

    mean_p = sum(pains) / len(pains)
    peak_p = max(pains)
    # Blend mean and peak so crossing deep into late hours is reflected accurately
    raw_pain = (0.7 * mean_p + 0.3 * peak_p) * participant.weight
    effective_pain = raw_pain + history_weight * participant.history_pain

    available = True
    for b in participant.busy:
        if b.start < end_utc and start_utc < b.end:
            available = False
            break

    return ParticipantSlotAssessment(
        participant=participant.name,
        timezone=participant.timezone,
        local_start=local_start,
        local_end=local_end,
        tz_abbr=tz_abbr,
        utc_offset=utc_offset,
        band=worst_band,
        pain=round(raw_pain, 3),
        effective_pain=round(effective_pain, 3),
        required=participant.required,
        available=available,
    )


def compute_gini(values: Sequence[float]) -> float:
    """Compute the Gini inequality index in ``[0, 1)`` for non-negative pain values."""
    n = len(values)
    if n <= 1:
        return 0.0
    total = sum(values)
    if total <= 1e-12:
        return 0.0
    sorted_vals = sorted(values)
    weighted_sum = sum((2 * (i + 1) - n - 1) * v for i, v in enumerate(sorted_vals))
    return max(0.0, min(1.0, weighted_sum / (n * total)))


def score_candidate_slot(
    participants: Sequence[Participant],
    start_utc: datetime,
    end_utc: datetime,
    *,
    equity_weight: float = 0.6,
    history_weight: float = 0.25,
    dst_transitions: Sequence[DSTTransition] = (),
) -> CandidateSlot:
    """Score a candidate UTC slot across all participants using the fairness pain-index."""
    assessments = tuple(
        assess_participant_slot(p, start_utc, end_utc, history_weight=history_weight)
        for p in participants
    )

    pains = [a.pain for a in assessments]
    eff_pains = [a.effective_pain for a in assessments]
    n = len(assessments)

    total_pain = sum(pains)
    mean_pain = total_pain / n if n else 0.0
    max_pain = max(pains) if pains else 0.0
    gini = compute_gini(pains)

    eff_mean = sum(eff_pains) / n if n else 0.0
    eff_max = max(eff_pains) if eff_pains else 0.0
    variance = sum((x - eff_mean) ** 2 for x in eff_pains) / n if n else 0.0
    eff_std = math.sqrt(variance)

    # Composite objective minimized by the solver:
    # combines mean discomfort with minimax peak discomfort and cross-region spread.
    # Subtract the constant baseline mean of historical pain so penalty_index stays
    # interpretable when history_pain is zero or uniform.
    hist_baseline = sum(history_weight * p.history_pain for p in participants) / n if n else 0.0
    adjusted_eff_max = max(max_pain, eff_max - hist_baseline)
    penalty_index = mean_pain + equity_weight * (0.6 * adjusted_eff_max + 0.4 * eff_std)

    # Normalize to an intuitive 0..100 fairness score (100 = everyone inside core hours)
    fairness_score = 100.0 / (1.0 + 0.18 * penalty_index)

    # Flag if any participant's timezone transitions DST within +/- 24 hours of the slot
    nearby_dst = any(
        abs((tr.transition_utc - start_utc).total_seconds()) <= 86400 for tr in dst_transitions
    )

    return CandidateSlot(
        start_utc=start_utc,
        end_utc=end_utc,
        assessments=assessments,
        total_pain=round(total_pain, 3),
        mean_pain=round(mean_pain, 3),
        max_pain=round(max_pain, 3),
        gini_index=round(gini, 3),
        penalty_index=round(penalty_index, 4),
        fairness_score=round(fairness_score, 1),
        dst_transition_nearby=nearby_dst,
    )
