"""Multi-timezone availability intersection and fairness-weighted meeting slot solver."""

from .ics_io import ICSParseError, generate_ics_invite, parse_ics_busy_blocks, parse_ics_file
from .intervals import (
    clip_intervals,
    expand_working_windows,
    intersect_all,
    merge_intervals,
    pad_intervals,
    subtract_intervals,
)
from .loader import ConfigError, load_team_config, parse_participant_spec
from .models import (
    CandidateSlot,
    Interval,
    Participant,
    ParticipantSlotAssessment,
    SolveConfig,
    SolveResult,
    TimeRange,
    WorkingHours,
)
from .scoring import assess_participant_slot, compute_gini, score_candidate_slot
from .solver import solve_slots
from .tz import (
    DSTTransition,
    TimezoneResolutionError,
    detect_dst_transitions,
    format_utc_offset,
    resolve_timezone,
)

__version__ = "0.1.0"

__all__ = [
    "CandidateSlot",
    "ConfigError",
    "DSTTransition",
    "ICSParseError",
    "Interval",
    "Participant",
    "ParticipantSlotAssessment",
    "SolveConfig",
    "SolveResult",
    "TimeRange",
    "TimezoneResolutionError",
    "WorkingHours",
    "__version__",
    "assess_participant_slot",
    "clip_intervals",
    "compute_gini",
    "detect_dst_transitions",
    "expand_working_windows",
    "format_utc_offset",
    "generate_ics_invite",
    "intersect_all",
    "load_team_config",
    "merge_intervals",
    "pad_intervals",
    "parse_ics_busy_blocks",
    "parse_ics_file",
    "parse_participant_spec",
    "resolve_timezone",
    "score_candidate_slot",
    "solve_slots",
    "subtract_intervals",
]
