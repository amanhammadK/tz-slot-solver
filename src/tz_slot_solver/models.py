"""Core data models for multi-timezone availability and fairness scoring."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Literal

from .tz import DSTTransition

PainBand = Literal["core", "early_flex", "late_flex", "outside", "weekend"]

WEEKDAY_MAP: dict[str, int] = {
    "mon": 0,
    "monday": 0,
    "tue": 1,
    "tuesday": 1,
    "wed": 2,
    "wednesday": 2,
    "thu": 3,
    "thursday": 3,
    "fri": 4,
    "friday": 4,
    "sat": 5,
    "saturday": 5,
    "sun": 6,
    "sunday": 6,
}

DEFAULT_WORKDAYS: frozenset[int] = frozenset({0, 1, 2, 3, 4})


def parse_clock_minutes(value: str) -> int:
    """Parse 'HH:MM' (00:00..24:00) into minutes from midnight."""
    text = value.strip()
    parts = text.split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid time '{value}'; expected HH:MM")
    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except ValueError as exc:
        raise ValueError(f"Invalid time '{value}'; expected numeric HH:MM") from exc
    if hour == 24 and minute == 0:
        return 1440
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Time '{value}' out of range 00:00..24:00")
    return hour * 60 + minute


def format_clock_minutes(total_minutes: int) -> str:
    """Format minutes from midnight (0..1440) as 'HH:MM'."""
    hours, minutes = divmod(total_minutes, 60)
    return f"{hours:02d}:{minutes:02d}"


@dataclass(frozen=True, slots=True)
class TimeRange:
    """Half-open local wall-clock time range ``[start_minute, end_minute)``."""

    start_minute: int
    end_minute: int

    def __post_init__(self) -> None:
        if not (0 <= self.start_minute < self.end_minute <= 1440):
            raise ValueError(
                f"Invalid TimeRange [{self.start_minute}, {self.end_minute}); "
                "must satisfy 0 <= start < end <= 1440"
            )

    @classmethod
    def parse(cls, spec: str) -> TimeRange:
        """Parse 'HH:MM-HH:MM' into a TimeRange."""
        parts = spec.strip().split("-")
        if len(parts) != 2:
            raise ValueError(f"Invalid time range '{spec}'; expected 'HH:MM-HH:MM'")
        return cls(parse_clock_minutes(parts[0]), parse_clock_minutes(parts[1]))

    def __str__(self) -> str:
        return f"{format_clock_minutes(self.start_minute)}-{format_clock_minutes(self.end_minute)}"


@dataclass(frozen=True, slots=True)
class WorkingHours:
    """Local working and flexible stretch hours for a participant."""

    core: TimeRange = field(default_factory=lambda: TimeRange(9 * 60, 17 * 60))
    flex: TimeRange = field(default_factory=lambda: TimeRange(7 * 60, 21 * 60))
    workdays: frozenset[int] = DEFAULT_WORKDAYS
    avoid_lunch: TimeRange | None = None

    def __post_init__(self) -> None:
        if (
            self.flex.start_minute > self.core.start_minute
            or self.flex.end_minute < self.core.end_minute
        ):
            raise ValueError(f"Flex range ({self.flex}) must enclose core range ({self.core})")
        if not self.workdays or any(d < 0 or d > 6 for d in self.workdays):
            raise ValueError("workdays must be a non-empty subset of 0..6 (Mon..Sun)")


@dataclass(frozen=True, order=True, slots=True)
class Interval:
    """UTC half-open time interval ``[start, end)``."""

    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.start.tzinfo is None or self.end.tzinfo is None:
            raise ValueError("Interval datetimes must be timezone-aware")
        start_utc = self.start.astimezone(timezone.utc)
        end_utc = self.end.astimezone(timezone.utc)
        if end_utc <= start_utc:
            raise ValueError(
                f"Interval end ({end_utc.isoformat()}) must be after "
                f"start ({start_utc.isoformat()})"
            )
        object.__setattr__(self, "start", start_utc)
        object.__setattr__(self, "end", end_utc)

    @property
    def duration_minutes(self) -> float:
        return (self.end - self.start).total_seconds() / 60.0

    def overlaps(self, other: Interval) -> bool:
        return self.start < other.end and other.start < self.end


@dataclass(frozen=True, slots=True)
class Participant:
    """A meeting participant with timezone, working hours, and busy intervals."""

    name: str
    timezone: str
    working_hours: WorkingHours = field(default_factory=WorkingHours)
    busy: tuple[Interval, ...] = ()
    weight: float = 1.0
    required: bool = True
    history_pain: float = 0.0
    email: str | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("Participant name must not be empty")
        if self.weight <= 0:
            raise ValueError(f"Participant weight must be positive, got {self.weight}")
        if self.history_pain < 0:
            raise ValueError(f"history_pain must be non-negative, got {self.history_pain}")


@dataclass(frozen=True, slots=True)
class ParticipantSlotAssessment:
    """Per-participant local representation and pain score for a candidate slot."""

    participant: str
    timezone: str
    local_start: datetime
    local_end: datetime
    tz_abbr: str
    utc_offset: str
    band: PainBand
    pain: float
    effective_pain: float
    required: bool = True
    available: bool = True


@dataclass(frozen=True, slots=True)
class CandidateSlot:
    """A scored candidate meeting slot across all participants."""

    start_utc: datetime
    end_utc: datetime
    assessments: tuple[ParticipantSlotAssessment, ...]
    total_pain: float
    mean_pain: float
    max_pain: float
    gini_index: float
    penalty_index: float
    fairness_score: float
    dst_transition_nearby: bool = False


@dataclass(frozen=True, slots=True)
class SolveConfig:
    """Configuration controlling slot intersection search and fairness scoring."""

    start_utc: datetime
    end_utc: datetime
    duration_minutes: int = 60
    step_minutes: int = 30
    top_k: int = 5
    allow_flex: bool = True
    allow_outside: bool = False
    allow_weekends: bool = False
    buffer_minutes: int = 0
    equity_weight: float = 0.6
    history_weight: float = 0.25
    distinct_only: bool = False

    def __post_init__(self) -> None:
        if self.start_utc.tzinfo is None or self.end_utc.tzinfo is None:
            raise ValueError("start_utc and end_utc must be timezone-aware")
        start = self.start_utc.astimezone(timezone.utc)
        end = self.end_utc.astimezone(timezone.utc)
        if end <= start:
            raise ValueError("Search window end must be strictly after start")
        object.__setattr__(self, "start_utc", start)
        object.__setattr__(self, "end_utc", end)
        if self.duration_minutes <= 0:
            raise ValueError("duration_minutes must be positive")
        if self.step_minutes <= 0:
            raise ValueError("step_minutes must be positive")
        if self.top_k <= 0:
            raise ValueError("top_k must be positive")
        if self.buffer_minutes < 0:
            raise ValueError("buffer_minutes must be non-negative")
        if self.equity_weight < 0:
            raise ValueError("equity_weight must be non-negative")
        if self.history_weight < 0:
            raise ValueError("history_weight must be non-negative")


@dataclass(frozen=True, slots=True)
class SolveResult:
    """Complete output of a scheduling solve run."""

    config: SolveConfig
    participants: tuple[Participant, ...]
    slots: tuple[CandidateSlot, ...]
    total_candidates_evaluated: int
    dst_transitions: tuple[DSTTransition, ...]
    diagnostics: tuple[str, ...] = ()
