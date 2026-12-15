"""Command-line interface for tz-slot-solver."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import __version__
from .formatters import (
    format_availability_matrix,
    format_dst_table,
    format_ics_blocks_table,
    format_solve_json,
    format_solve_table,
)
from .ics_io import ICSParseError, generate_ics_invite, parse_ics_file
from .loader import (
    ConfigError,
    attach_ics_to_participants,
    load_team_config,
    parse_iso_datetime,
    parse_participant_spec,
)
from .models import Participant, SolveConfig
from .solver import solve_slots
from .tz import (
    DSTTransition,
    TimezoneResolutionError,
    canonicalize_tz_name,
    detect_dst_transitions,
    resolve_timezone,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tz-slot-solver",
        description=(
            "Multi-timezone availability intersection and fairness-weighted meeting slot solver "
            "using IANA zoneinfo and RFC 5545 ICS busy blocks."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    subparsers = parser.add_subparsers(dest="command", required=True)

    # --- solve subcommand ---
    solve_p = subparsers.add_parser(
        "solve",
        help="Find and rank fair meeting slots across distributed timezones.",
    )
    solve_p.add_argument("--config", type=str, help="Path to JSON team configuration file.")
    solve_p.add_argument(
        "-p",
        "--participant",
        action="append",
        default=[],
        help="Inline participant spec: 'Name=IANA/TZ[@HH:MM-HH:MM[|HH:MM-HH:MM]]' (repeatable).",
    )
    solve_p.add_argument(
        "--ics",
        action="append",
        default=[],
        help="Attach an .ics calendar to a participant: 'Name=path/to/cal.ics' (repeatable).",
    )
    solve_p.add_argument(
        "--from",
        dest="start",
        type=str,
        help="Search window start (ISO date YYYY-MM-DD or ISO datetime, default: today 00:00Z).",
    )
    solve_p.add_argument(
        "--to",
        dest="end",
        type=str,
        help="Search window end (ISO date YYYY-MM-DD or ISO datetime, default: --from + --days).",
    )
    solve_p.add_argument(
        "--days",
        type=int,
        default=5,
        help="Window length in days when --to is omitted (default: 5).",
    )
    solve_p.add_argument(
        "--duration",
        type=int,
        default=60,
        help="Meeting duration in minutes (default: 60).",
    )
    solve_p.add_argument(
        "--step",
        type=int,
        default=30,
        help="Candidate slot start granularity in minutes (default: 30).",
    )
    solve_p.add_argument(
        "--top",
        type=int,
        default=5,
        help="Number of top-ranked slots to output (default: 5).",
    )
    solve_p.add_argument(
        "--buffer",
        type=int,
        default=0,
        help="Padding minutes around busy calendar blocks (default: 0).",
    )
    solve_p.add_argument(
        "--strict-core",
        action="store_true",
        help="Restrict slots strictly to participants' core working hours (disable flex stretch).",
    )
    solve_p.add_argument(
        "--allow-outside",
        action="store_true",
        help="Permit slots outside flex windows for extreme global timezone spans.",
    )
    solve_p.add_argument(
        "--allow-weekends",
        action="store_true",
        help="Include non-workday / weekend dates in the availability search.",
    )
    solve_p.add_argument(
        "--equity-weight",
        type=float,
        default=0.6,
        help="Fairness penalty weight on peak discomfort and cross-region spread (default: 0.6).",
    )
    solve_p.add_argument(
        "--history-weight",
        type=float,
        default=0.25,
        help="Rotation equity weight applied to participants' historical pain (default: 0.25).",
    )
    solve_p.add_argument(
        "--distinct",
        action="store_true",
        help="Return only non-overlapping candidate slots in the top-K ranking.",
    )
    solve_p.add_argument(
        "--format",
        choices=("table", "json", "ics"),
        default="table",
        help="Output format on stdout (default: table).",
    )
    solve_p.add_argument(
        "--slot-index",
        type=int,
        default=1,
        help="1-based ranked slot index to export when emitting ICS (default: 1).",
    )
    solve_p.add_argument(
        "--ics-out",
        type=str,
        help="Optional output path to write a calendar invite .ics for the selected slot.",
    )
    solve_p.add_argument(
        "--title",
        type=str,
        default="Distributed Team Sync",
        help="Meeting SUMMARY title used in generated .ics invites.",
    )
    solve_p.add_argument(
        "--location",
        type=str,
        default="",
        help="Optional meeting LOCATION (URL or room) for generated .ics invites.",
    )
    solve_p.add_argument(
        "--organizer",
        type=str,
        default=None,
        help="Optional organizer email address for generated .ics invites.",
    )

    # --- inspect-ics subcommand ---
    ics_p = subparsers.add_parser(
        "inspect-ics",
        help="Parse and inspect busy intervals from an RFC 5545 .ics file.",
    )
    ics_p.add_argument("path", type=str, help="Path to the .ics file.")
    ics_p.add_argument(
        "--tz",
        type=str,
        default="UTC",
        help="Default timezone for floating/all-day events and local display (default: UTC).",
    )
    ics_p.add_argument(
        "--from", dest="start", type=str, help="Optional filter start (ISO date/datetime)."
    )
    ics_p.add_argument(
        "--to", dest="end", type=str, help="Optional filter end (ISO date/datetime)."
    )
    ics_p.add_argument(
        "--format",
        choices=("table", "json"),
        default="table",
        help="Output format (default: table).",
    )

    # --- matrix subcommand ---
    mat_p = subparsers.add_parser(
        "matrix",
        help="Display a 24-hour UTC availability heatmap across participants for a specific date.",
    )
    mat_p.add_argument("--config", type=str, help="Path to JSON team configuration file.")
    mat_p.add_argument(
        "-p",
        "--participant",
        action="append",
        default=[],
        help="Inline participant spec (repeatable).",
    )
    mat_p.add_argument(
        "--ics",
        action="append",
        default=[],
        help="Attach .ics calendar: 'Name=path.ics' (repeatable).",
    )
    mat_p.add_argument(
        "--date",
        type=str,
        required=True,
        help="Target UTC date in YYYY-MM-DD format.",
    )

    # --- check-dst subcommand ---
    dst_p = subparsers.add_parser(
        "check-dst",
        help="Detect DST offset transitions across timezones in a date range.",
    )
    dst_p.add_argument(
        "--config", type=str, help="Optional JSON team config to read timezones from."
    )
    dst_p.add_argument(
        "--tz",
        action="append",
        default=[],
        help="IANA timezone to inspect (repeatable).",
    )
    dst_p.add_argument(
        "--from", dest="start", type=str, required=True, help="Range start (YYYY-MM-DD)."
    )
    dst_p.add_argument("--to", dest="end", type=str, required=True, help="Range end (YYYY-MM-DD).")
    dst_p.add_argument(
        "--format",
        choices=("table", "json"),
        default="table",
        help="Output format (default: table).",
    )

    return parser


def _load_participants_from_args(
    config_path: str | None,
    inline_specs: list[str],
    ics_bindings: list[str],
    window_start: datetime | None,
    window_end: datetime | None,
) -> list[Participant]:
    participants: list[Participant] = []
    if config_path:
        participants.extend(
            load_team_config(
                config_path,
                window_start=window_start,
                window_end=window_end,
            )
        )
    for spec in inline_specs:
        participants.append(parse_participant_spec(spec))
    if not participants:
        raise ConfigError("Provide at least one participant via --config or --participant (-p).")
    return attach_ics_to_participants(
        participants,
        ics_bindings,
        window_start=window_start,
        window_end=window_end,
    )


def _resolve_window(
    start_str: str | None,
    end_str: str | None,
    days: int,
) -> tuple[datetime, datetime]:
    if days <= 0:
        raise ConfigError("--days must be positive")
    if start_str:
        start_utc = parse_iso_datetime(start_str, default_tz_name="UTC", end_of_day=False)
    else:
        today = datetime.now(timezone.utc).date()
        start_utc = datetime(today.year, today.month, today.day, tzinfo=timezone.utc)

    if end_str:
        if len(end_str.strip()) == 10:
            # Treat date-only --to inclusively through the end of that UTC day
            end_utc = parse_iso_datetime(
                end_str, default_tz_name="UTC", end_of_day=False
            ) + timedelta(days=1)
        else:
            end_utc = parse_iso_datetime(end_str, default_tz_name="UTC", end_of_day=False)
    else:
        end_utc = start_utc + timedelta(days=days)

    if end_utc <= start_utc:
        raise ConfigError("Search window end (--to) must be strictly after start (--from).")
    return start_utc, end_utc


def _cmd_solve(args: argparse.Namespace) -> int:
    start_utc, end_utc = _resolve_window(args.start, args.end, args.days)
    participants = _load_participants_from_args(
        config_path=args.config,
        inline_specs=args.participant,
        ics_bindings=args.ics,
        window_start=start_utc,
        window_end=end_utc,
    )
    config = SolveConfig(
        start_utc=start_utc,
        end_utc=end_utc,
        duration_minutes=args.duration,
        step_minutes=args.step,
        top_k=args.top,
        allow_flex=not args.strict_core,
        allow_outside=args.allow_outside,
        allow_weekends=args.allow_weekends,
        buffer_minutes=args.buffer,
        equity_weight=args.equity_weight,
        history_weight=args.history_weight,
        distinct_only=args.distinct,
    )

    result = solve_slots(participants, config)

    if not result.slots:
        if args.format == "json":
            print(format_solve_json(result))
        elif args.format == "ics":
            print(
                "Error: no valid meeting slots found; cannot generate .ics invite.", file=sys.stderr
            )
        else:
            print(format_solve_table(result))
        return 3

    slot_idx = args.slot_index - 1
    if args.format == "ics" or args.ics_out:
        if not (0 <= slot_idx < len(result.slots)):
            raise ConfigError(
                f"--slot-index {args.slot_index} out of range (1..{len(result.slots)})"
            )
        ics_payload = generate_ics_invite(
            result.slots[slot_idx],
            result.participants,
            summary=args.title,
            location=args.location,
            organizer=args.organizer,
        )
        if args.ics_out:
            out_path = Path(args.ics_out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(ics_payload, encoding="utf-8", newline="")
        if args.format == "ics":
            sys.stdout.write(ics_payload)
            return 0

    if args.format == "json":
        print(format_solve_json(result))
    else:
        print(format_solve_table(result))
    return 0


def _cmd_inspect_ics(args: argparse.Namespace) -> int:
    tz_name = canonicalize_tz_name(args.tz)
    resolve_timezone(tz_name)
    start_utc = parse_iso_datetime(args.start, default_tz_name=tz_name) if args.start else None
    end_utc = (
        (
            parse_iso_datetime(args.end, default_tz_name=tz_name) + timedelta(days=1)
            if len(args.end.strip()) == 10
            else parse_iso_datetime(args.end, default_tz_name=tz_name)
        )
        if args.end
        else None
    )

    ics_path = Path(args.path)
    if not ics_path.exists():
        raise ConfigError(f"ICS file not found: {ics_path}")

    blocks = parse_ics_file(
        ics_path,
        default_timezone=tz_name,
        window_start=start_utc,
        window_end=end_utc,
    )
    if args.format == "json":
        tz = resolve_timezone(tz_name)
        payload = {
            "source": str(ics_path),
            "display_timezone": tz_name,
            "count": len(blocks),
            "busy_blocks": [
                {
                    "start_utc": b.start.isoformat(),
                    "end_utc": b.end.isoformat(),
                    "local_start": b.start.astimezone(tz).isoformat(),
                    "local_end": b.end.astimezone(tz).isoformat(),
                    "duration_minutes": int(round(b.duration_minutes)),
                }
                for b in blocks
            ],
        }
        print(json.dumps(payload, indent=2))
    else:
        print(format_ics_blocks_table(blocks, tz_name, str(ics_path)))
    return 0


def _cmd_matrix(args: argparse.Namespace) -> int:
    try:
        target = date.fromisoformat(args.date.strip())
    except ValueError as exc:
        raise ConfigError(f"Invalid --date {args.date!r}; expected YYYY-MM-DD") from exc

    win_start = datetime(target.year, target.month, target.day, tzinfo=timezone.utc)
    win_end = win_start + timedelta(days=1)
    participants = _load_participants_from_args(
        config_path=args.config,
        inline_specs=args.participant,
        ics_bindings=args.ics,
        window_start=win_start,
        window_end=win_end,
    )
    print(format_availability_matrix(participants, target))
    return 0


def _cmd_check_dst(args: argparse.Namespace) -> int:
    start_utc, end_utc = _resolve_window(args.start, args.end, days=30)
    tz_names: list[str] = []
    if args.config:
        for p in load_team_config(args.config):
            if p.timezone not in tz_names:
                tz_names.append(p.timezone)
    for raw_tz in args.tz:
        canon = canonicalize_tz_name(raw_tz)
        resolve_timezone(canon)
        if canon not in tz_names:
            tz_names.append(canon)
    if not tz_names:
        raise ConfigError("Provide at least one timezone via --tz or --config.")

    transitions: list[DSTTransition] = []
    for tz_name in tz_names:
        transitions.extend(detect_dst_transitions(tz_name, start_utc, end_utc))
    transitions.sort(key=lambda tr: (tr.transition_utc, tr.timezone))

    if args.format == "json":
        payload = {
            "start_utc": start_utc.isoformat(),
            "end_utc": end_utc.isoformat(),
            "timezones": tz_names,
            "transitions": [
                {
                    "timezone": tr.timezone,
                    "transition_utc": tr.transition_utc.isoformat(),
                    "abbr_before": tr.abbr_before,
                    "abbr_after": tr.abbr_after,
                    "shift_minutes": tr.shift_minutes,
                }
                for tr in transitions
            ],
        }
        print(json.dumps(payload, indent=2))
    else:
        print(format_dst_table(transitions, start_utc, end_utc))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint returning process exit code."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    try:
        if args.command == "solve":
            return _cmd_solve(args)
        if args.command == "inspect-ics":
            return _cmd_inspect_ics(args)
        if args.command == "matrix":
            return _cmd_matrix(args)
        if args.command == "check-dst":
            return _cmd_check_dst(args)
        parser.error(f"Unknown command: {args.command}")
        return 2
    except (ConfigError, ICSParseError, TimezoneResolutionError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
