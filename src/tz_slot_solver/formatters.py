"""ASCII table, availability matrix, and JSON output formatters."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from .models import Interval, PainBand, Participant, SolveResult
from .scoring import minute_pain_and_band
from .tz import DSTTransition, format_utc_offset, resolve_timezone

_BAND_SHORT: dict[PainBand, str] = {
    "core": "core",
    "early_flex": "early",
    "late_flex": "late",
    "outside": "off",
    "weekend": "wknd",
}


def render_ascii_grid(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    """Render a clean pure-ASCII bordered table."""
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))

    sep = "+" + "+".join("-" * (w + 2) for w in widths) + "+"
    header_line = "|" + "|".join(f" {h:<{widths[i]}} " for i, h in enumerate(headers)) + "|"
    body_lines = [
        "|" + "|".join(f" {cell:<{widths[i]}} " for i, cell in enumerate(row)) + "|" for row in rows
    ]
    return "\n".join([sep, header_line, sep, *body_lines, sep])


def format_solve_table(result: SolveResult) -> str:
    """Render a SolveResult as a crisp multi-timezone ASCII table with diagnostics."""
    cfg = result.config
    start_label = cfg.start_utc.strftime("%Y-%m-%d %H:%M")
    end_label = cfg.end_utc.strftime("%Y-%m-%d %H:%M")
    lines: list[str] = [
        "tz-slot-solver :: Multi-Timezone Fairness Ranking",
        f"Window   : {start_label}Z -> {end_label}Z",
        (
            f"Meeting  : {cfg.duration_minutes}m (step {cfg.step_minutes}m, "
            f"buffer {cfg.buffer_minutes}m, equity_weight={cfg.equity_weight:.2f})"
        ),
        f"Evaluated: {result.total_candidates_evaluated} valid candidate slot(s) across "
        f"{len(result.participants)} participant(s)",
    ]

    if result.dst_transitions:
        lines.append("DST Watch:")
        for tr in result.dst_transitions:
            sign = "+" if tr.shift_minutes >= 0 else ""
            lines.append(
                f"  - {tr.timezone}: {tr.transition_utc.strftime('%Y-%m-%d %H:%M')}Z "
                f"({tr.abbr_before} -> {tr.abbr_after}, {sign}{tr.shift_minutes}m)"
            )

    lines.append("")

    if not result.slots:
        lines.append("No valid meeting slots found matching all constraints.")
        if result.diagnostics:
            lines.append("")
            lines.append("Diagnostics:")
            for diag in result.diagnostics:
                lines.append(f"  - {diag}")
        return "\n".join(lines)

    headers = ["#", "Score", "Pain (Avg/Max/Gini)", "UTC"] + [
        f"{p.name} ({p.timezone})" for p in result.participants
    ]
    rows: list[list[str]] = []

    for idx, slot in enumerate(result.slots, start=1):
        dst_flag = "*" if slot.dst_transition_nearby else ""
        utc_str = (
            f"{slot.start_utc.strftime('%a %m-%d %H:%M')}-"
            f"{slot.end_utc.strftime('%H:%M')}Z{dst_flag}"
        )
        pain_str = f"{slot.mean_pain:.2f} / {slot.max_pain:.2f} / {slot.gini_index:.2f}"
        row = [str(idx), f"{slot.fairness_score:5.1f}", pain_str, utc_str]
        for a in slot.assessments:
            tag = _BAND_SHORT[a.band]
            busy_mark = "!BUSY" if not a.available else ""
            cell = (
                f"{a.local_start.strftime('%a %H:%M')}-{a.local_end.strftime('%H:%M')} "
                f"{a.tz_abbr} [{tag}]{busy_mark}"
            )
            row.append(cell)
        rows.append(row)

    lines.append(render_ascii_grid(headers, rows))
    lines.append(
        "Legend: Score 0-100 (higher is fairer) | Bands: [core]=working hours, "
        "[early]/[late]=flex stretch, [off]=outside flex, [wknd]=weekend"
    )
    if any(slot.dst_transition_nearby for slot in result.slots):
        lines.append("Note: '*' marks slots within 24h of a participant DST transition.")
    return "\n".join(lines)


def format_solve_json(result: SolveResult) -> str:
    """Serialize a SolveResult to indented JSON."""
    payload: dict[str, Any] = {
        "window": {
            "start_utc": result.config.start_utc.isoformat(),
            "end_utc": result.config.end_utc.isoformat(),
            "duration_minutes": result.config.duration_minutes,
            "step_minutes": result.config.step_minutes,
            "buffer_minutes": result.config.buffer_minutes,
            "equity_weight": result.config.equity_weight,
        },
        "total_candidates_evaluated": result.total_candidates_evaluated,
        "dst_transitions": [
            {
                "timezone": tr.timezone,
                "transition_utc": tr.transition_utc.isoformat(),
                "abbr_before": tr.abbr_before,
                "abbr_after": tr.abbr_after,
                "shift_minutes": tr.shift_minutes,
            }
            for tr in result.dst_transitions
        ],
        "slots": [
            {
                "rank": idx,
                "start_utc": slot.start_utc.isoformat(),
                "end_utc": slot.end_utc.isoformat(),
                "fairness_score": slot.fairness_score,
                "penalty_index": slot.penalty_index,
                "total_pain": slot.total_pain,
                "mean_pain": slot.mean_pain,
                "max_pain": slot.max_pain,
                "gini_index": slot.gini_index,
                "dst_transition_nearby": slot.dst_transition_nearby,
                "participants": [
                    {
                        "name": a.participant,
                        "timezone": a.timezone,
                        "local_start": a.local_start.isoformat(),
                        "local_end": a.local_end.isoformat(),
                        "tz_abbr": a.tz_abbr,
                        "utc_offset": a.utc_offset,
                        "band": a.band,
                        "pain": a.pain,
                        "effective_pain": a.effective_pain,
                        "required": a.required,
                        "available": a.available,
                    }
                    for a in slot.assessments
                ],
            }
            for idx, slot in enumerate(result.slots, start=1)
        ],
        "diagnostics": list(result.diagnostics),
    }
    return json.dumps(payload, indent=2)


def format_availability_matrix(
    participants: Sequence[Participant],
    target_date: date,
) -> str:
    """Render a 24-hour UTC-indexed availability heatmap across participants for one date.

    Symbols per UTC hour:
      C = core working hour
      f = flex stretch hour (early/late)
      . = outside working/flex hours or weekend
      X = busy block overlap
    """
    day_start_utc = datetime.combine(target_date, time(0, 0), tzinfo=timezone.utc)
    lines: list[str] = [
        f"24-Hour UTC Availability Matrix for {target_date.isoformat()}",
        "Symbols: C=core  f=flex  .=off/weekend  X=busy",
        "",
    ]

    labels: list[str] = []
    for p in participants:
        off = format_utc_offset(day_start_utc.astimezone(resolve_timezone(p.timezone)))
        labels.append(f"{p.name} ({p.timezone} {off})")
    name_width = max(len("Participant (Timezone / Offset)"), *(len(lbl) for lbl in labels))
    hour_header = " ".join(f"{h:02d}" for h in range(24))
    lines.append(f"{'Participant (Timezone / Offset)':<{name_width}} | {hour_header}")
    lines.append("-" * name_width + "-+-" + "-" * len(hour_header))

    for p in participants:
        tz = resolve_timezone(p.timezone)
        offset_label = format_utc_offset(day_start_utc.astimezone(tz))
        label = f"{p.name} ({p.timezone} {offset_label})"
        cells: list[str] = []
        for h in range(24):
            slot_start = day_start_utc + timedelta(hours=h)
            slot_end = slot_start + timedelta(hours=1)
            is_busy = any(b.start < slot_end and slot_start < b.end for b in p.busy)
            if is_busy:
                cells.append(" X")
                continue
            mid_local = (slot_start + timedelta(minutes=30)).astimezone(tz)
            _, band = minute_pain_and_band(mid_local, p.working_hours)
            if band == "core":
                cells.append(" C")
            elif band in ("early_flex", "late_flex"):
                cells.append(" f")
            else:
                cells.append(" .")
        lines.append(f"{label:<{name_width}} | {' '.join(cells)}")

    return "\n".join(lines)


def format_dst_table(
    transitions: Sequence[DSTTransition], start_utc: datetime, end_utc: datetime
) -> str:
    """Format detected DST transitions as an ASCII table."""
    header = f"DST Transitions ({start_utc.strftime('%Y-%m-%d')} -> {end_utc.strftime('%Y-%m-%d')})"
    if not transitions:
        return f"{header}\nNo DST transitions detected in this window."

    rows = [
        [
            tr.timezone,
            tr.transition_utc.strftime("%Y-%m-%d %H:%M UTC"),
            f"{tr.abbr_before} -> {tr.abbr_after}",
            f"{'+' if tr.shift_minutes >= 0 else ''}{tr.shift_minutes}m",
        ]
        for tr in transitions
    ]
    return (
        header + "\n" + render_ascii_grid(["Timezone", "Transition (UTC)", "Abbrev", "Shift"], rows)
    )


def format_ics_blocks_table(
    blocks: Sequence[Interval],
    display_tz_name: str,
    source_path: str,
) -> str:
    """Format parsed ICS busy intervals as an ASCII table in UTC and target timezone."""
    tz = resolve_timezone(display_tz_name)
    title = f"Parsed ICS Busy Blocks :: {source_path} (display tz: {display_tz_name})"
    if not blocks:
        return f"{title}\nNo opaque busy blocks found in the requested window."

    rows: list[list[str]] = []
    for idx, iv in enumerate(blocks, start=1):
        ls = iv.start.astimezone(tz)
        le = iv.end.astimezone(tz)
        tz_label = ls.tzname() or ""
        local_cell = (
            f"{ls.strftime('%Y-%m-%d %H:%M')} -> {le.strftime('%Y-%m-%d %H:%M')} {tz_label}"
        ).strip()
        rows.append(
            [
                str(idx),
                f"{iv.start.strftime('%Y-%m-%d %H:%M')}Z -> {iv.end.strftime('%Y-%m-%d %H:%M')}Z",
                local_cell,
                f"{int(round(iv.duration_minutes))}m",
            ]
        )
    return (
        title
        + "\n"
        + render_ascii_grid(["#", "UTC Interval", f"Local ({display_tz_name})", "Duration"], rows)
    )
