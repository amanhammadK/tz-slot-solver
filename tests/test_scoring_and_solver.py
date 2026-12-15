"""Tests for fairness pain-index scoring, historical rotation, and multi-timezone solving."""

from __future__ import annotations

from datetime import datetime, timezone

from tz_slot_solver.models import Interval, Participant, SolveConfig, TimeRange, WorkingHours
from tz_slot_solver.scoring import compute_gini, score_candidate_slot
from tz_slot_solver.solver import solve_slots


def _utc(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=timezone.utc)


def test_core_hours_overlap_scores_perfect_100() -> None:
    participants = [
        Participant(name="London", timezone="Europe/London"),
        Participant(name="Karachi", timezone="Asia/Karachi"),
    ]
    # 10:00Z-11:00Z on Mon Mar 9: 10:00-11:00 GMT (core) and 15:00-16:00 PKT (core)
    slot = score_candidate_slot(participants, _utc(2026, 3, 9, 10, 0), _utc(2026, 3, 9, 11, 0))
    assert slot.total_pain == 0.0
    assert slot.max_pain == 0.0
    assert slot.gini_index == 0.0
    assert slot.fairness_score == 100.0
    assert all(a.band == "core" for a in slot.assessments)


def test_fairness_penalizes_concentrated_pain_over_shared_mild_stretch() -> None:
    # Two participants 12 hours apart: NYC (EDT = UTC-4 on Mar 9) and Singapore (UTC+8)
    # Core 09:00-17:00 for both -> zero core overlap.
    nyc = Participant(name="NYC", timezone="America/New_York")
    sg = Participant(name="Singapore", timezone="Asia/Singapore")

    # Shared stretch: 12:00Z-13:00Z -> NYC 08:00-09:00 (1h early), SG 20:00-21:00 (3h late)
    # Compare balanced 11:30Z-12:30Z (NYC 07:30-08:30, SG 19:30-20:30) vs punishing SG only:
    # 14:00Z-15:00Z (NYC 10:00-11:00 core=0 pain, SG 22:00-23:00 deep outside!)
    balanced = score_candidate_slot([nyc, sg], _utc(2026, 3, 9, 11, 0), _utc(2026, 3, 9, 12, 0))
    unfair = score_candidate_slot([nyc, sg], _utc(2026, 3, 9, 14, 0), _utc(2026, 3, 9, 15, 0))

    assert balanced.fairness_score > unfair.fairness_score
    assert balanced.penalty_index < unfair.penalty_index
    assert balanced.gini_index < unfair.gini_index
    assert compute_gini([2.0, 2.0, 2.0]) == 0.0
    assert compute_gini([0.0, 0.0, 6.0]) > 0.6


def test_four_region_global_team_prefers_balanced_slot() -> None:
    # Classic hardest 4-timezone distributed team: SF, London, Karachi, Tokyo
    team = [
        Participant(name="SF", timezone="America/Los_Angeles"),
        Participant(name="London", timezone="Europe/London"),
        Participant(name="Karachi", timezone="Asia/Karachi"),
        Participant(name="Tokyo", timezone="Asia/Tokyo"),
    ]
    cfg = SolveConfig(
        start_utc=_utc(2026, 3, 9, 0, 0),
        end_utc=_utc(2026, 3, 10, 0, 0),
        duration_minutes=60,
        step_minutes=30,
        top_k=3,
        allow_flex=True,
        allow_outside=True,
    )
    res = solve_slots(team, cfg)
    assert len(res.slots) == 3
    best = res.slots[0]

    # Best slot balances the 16-hour span evenly between SF (05:30-06:30 PDT)
    # and Tokyo (21:30-22:30 JST) with equal peak pain rather than punishing one end
    by_name = {a.participant: a for a in best.assessments}
    assert by_name["SF"].local_start.hour == 5 and by_name["SF"].local_start.minute == 30
    assert by_name["London"].band == "core"
    assert by_name["Karachi"].band == "late_flex"
    assert by_name["Tokyo"].local_start.hour == 21 and by_name["Tokyo"].local_start.minute == 30
    assert abs(by_name["SF"].pain - by_name["Tokyo"].pain) < 0.01


def test_history_pain_rotation_protects_previously_burdened_region() -> None:
    # NYC (EDT=UTC-4) and Singapore (UTC+8) on Mon Mar 9:
    # 11:00Z-12:00Z -> NYC 07:00-08:00 (2h early), SG 19:00-20:00 (2h late) -> symmetric!
    # 12:00Z-13:00Z -> NYC 08:00-09:00 (1h early), SG 20:00-21:00 (3h late) -> spares NYC
    # 10:00Z-11:00Z -> NYC 06:00-07:00 (3h early), SG 18:00-19:00 (1h late) -> spares SG
    nyc_burdened = Participant(name="NYC", timezone="America/New_York", history_pain=10.0)
    sg_fresh = Participant(name="SG", timezone="Asia/Singapore", history_pain=0.0)

    cfg = SolveConfig(
        start_utc=_utc(2026, 3, 9, 0, 0),
        end_utc=_utc(2026, 3, 10, 0, 0),
        duration_minutes=60,
        step_minutes=60,
        allow_flex=True,
        allow_outside=True,
        equity_weight=0.8,
        history_weight=0.5,
    )
    res_protect_nyc = solve_slots([nyc_burdened, sg_fresh], cfg)
    best_protect_nyc = res_protect_nyc.slots[0]

    nyc_fresh = Participant(name="NYC", timezone="America/New_York", history_pain=0.0)
    sg_burdened = Participant(name="SG", timezone="Asia/Singapore", history_pain=10.0)
    res_protect_sg = solve_slots([nyc_fresh, sg_burdened], cfg)
    best_protect_sg = res_protect_sg.slots[0]

    # Protecting NYC shifts the slot later in UTC; protecting SG shifts it earlier
    assert best_protect_nyc.start_utc > best_protect_sg.start_utc


def test_busy_blocks_and_buffer_minutes_exclude_adjacent_slots() -> None:
    alice = Participant(
        name="Alice",
        timezone="Europe/London",
        working_hours=WorkingHours(
            core=TimeRange.parse("09:00-12:00"),
            flex=TimeRange.parse("09:00-12:00"),
        ),
        busy=(Interval(_utc(2026, 3, 9, 10, 0), _utc(2026, 3, 9, 11, 0)),),
    )
    cfg = SolveConfig(
        start_utc=_utc(2026, 3, 9, 0, 0),
        end_utc=_utc(2026, 3, 10, 0, 0),
        duration_minutes=45,
        step_minutes=15,
        buffer_minutes=15,
        allow_flex=False,
    )
    res = solve_slots([alice], cfg)
    # 10:00-11:00 padded by 15m -> 09:45-11:15 busy; only 09:00-09:45 and 11:15-12:00 fit 45m
    starts = sorted(s.start_utc for s in res.slots)
    assert starts == [_utc(2026, 3, 9, 9, 0), _utc(2026, 3, 9, 11, 15)]


def test_distinct_flag_returns_non_overlapping_slots() -> None:
    participants = [
        Participant(name="London", timezone="Europe/London"),
        Participant(name="Berlin", timezone="Europe/Berlin"),
    ]
    cfg = SolveConfig(
        start_utc=_utc(2026, 3, 9, 0, 0),
        end_utc=_utc(2026, 3, 10, 0, 0),
        duration_minutes=60,
        step_minutes=30,
        top_k=4,
        distinct_only=True,
    )
    res = solve_slots(participants, cfg)
    assert len(res.slots) == 4
    ordered = sorted(res.slots, key=lambda s: s.start_utc)
    for prev, nxt in zip(ordered, ordered[1:], strict=False):
        assert prev.end_utc <= nxt.start_utc


def test_empty_intersection_produces_pairwise_diagnostics() -> None:
    la = Participant(
        name="LA",
        timezone="America/Los_Angeles",
        working_hours=WorkingHours(
            core=TimeRange.parse("09:00-17:00"), flex=TimeRange.parse("09:00-17:00")
        ),
    )
    tokyo = Participant(
        name="Tokyo",
        timezone="Asia/Tokyo",
        working_hours=WorkingHours(
            core=TimeRange.parse("09:00-17:00"), flex=TimeRange.parse("09:00-17:00")
        ),
    )
    cfg = SolveConfig(
        start_utc=_utc(2026, 3, 9, 0, 0),
        end_utc=_utc(2026, 3, 10, 0, 0),
        duration_minutes=60,
        allow_flex=False,
        allow_outside=False,
    )
    res = solve_slots([la, tokyo], cfg)
    assert res.slots == ()
    assert any("LA" in d and "Tokyo" in d for d in res.diagnostics)
    assert any("--allow-outside" in d for d in res.diagnostics)
