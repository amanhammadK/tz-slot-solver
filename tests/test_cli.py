"""End-to-end CLI tests covering subcommands, JSON/ICS outputs, and exit codes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tz_slot_solver.cli import main


def test_cli_solve_inline_participants_table_output(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(
        [
            "solve",
            "-p",
            "Alice=America/Los_Angeles@09:00-17:00",
            "-p",
            "Ben=Europe/London@09:00-17:00",
            "-p",
            "Zara=Asia/Karachi@09:00-17:00",
            "--from",
            "2026-03-09",
            "--days",
            "2",
            "--duration",
            "60",
            "--top",
            "3",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "tz-slot-solver :: Multi-Timezone Fairness Ranking" in captured.out
    assert "Alice (America/Los_Angeles)" in captured.out
    assert "Zara (Asia/Karachi)" in captured.out
    # DST transition on 2026-03-08 is within 24h margin of 2026-03-09
    assert "DST Watch:" in captured.out


def test_cli_solve_config_with_ics_json_and_ics_out(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    alice_ics = tmp_path / "alice.ics"
    alice_ics.write_text(
        "\n".join(
            [
                "BEGIN:VCALENDAR",
                "VERSION:2.0",
                "BEGIN:VEVENT",
                "DTSTART;TZID=America/Los_Angeles:20260309T090000",
                "DTEND;TZID=America/Los_Angeles:20260309T110000",
                "END:VEVENT",
                "END:VCALENDAR",
            ]
        ),
        encoding="utf-8",
    )

    config_file = tmp_path / "team.json"
    config_file.write_text(
        json.dumps(
            {
                "participants": [
                    {
                        "name": "Alice",
                        "timezone": "America/Los_Angeles",
                        "email": "alice@example.com",
                        "working_hours": {"core": "09:00-17:00", "flex": "07:00-20:00"},
                        "ics": "alice.ics",
                    },
                    {
                        "name": "Bilal",
                        "timezone": "Asia/Karachi",
                        "email": "bilal@example.com",
                        "working_hours": {"core": "09:00-18:00", "flex": "08:00-21:00"},
                        "busy": [
                            {
                                "start": "2026-03-09T14:00:00+05:00",
                                "end": "2026-03-09T16:00:00+05:00",
                            }
                        ],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    out_ics = tmp_path / "invite.ics"
    code = main(
        [
            "solve",
            "--config",
            str(config_file),
            "--from",
            "2026-03-09",
            "--to",
            "2026-03-09",
            "--duration",
            "60",
            "--format",
            "json",
            "--ics-out",
            str(out_ics),
            "--title",
            "Platform Sync",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0

    data = json.loads(captured.out)
    assert len(data["slots"]) >= 1
    top = data["slots"][0]
    assert top["rank"] == 1
    assert "fairness_score" in top
    # Alice is busy 09:00-11:00 PDT (= 16:00Z-18:00Z), so top slot must not overlap 16:00Z-18:00Z
    assert not (
        top["start_utc"] >= "2026-03-09T16:00:00+00:00"
        and top["start_utc"] < "2026-03-09T18:00:00+00:00"
    )

    assert out_ics.exists()
    invite_text = out_ics.read_text(encoding="utf-8")
    assert "SUMMARY:Platform Sync" in invite_text
    assert "BEGIN:VEVENT" in invite_text


def test_cli_solve_returns_exit_3_when_no_slots_found(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(
        [
            "solve",
            "-p",
            "LA=America/Los_Angeles@09:00-17:00",
            "-p",
            "Tokyo=Asia/Tokyo@09:00-17:00",
            "--from",
            "2026-03-09",
            "--to",
            "2026-03-09",
            "--strict-core",
        ]
    )
    captured = capsys.readouterr()
    assert code == 3
    assert "No valid meeting slots found" in captured.out


def test_cli_solve_returns_exit_2_on_invalid_inputs(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    assert main(["solve", "--config", str(bad_json)]) == 2
    assert "Malformed JSON" in capsys.readouterr().err

    assert main(["solve", "-p", "Bob=Invalid/Zone"]) == 2
    assert "Unknown or unavailable IANA timezone" in capsys.readouterr().err

    assert main(["solve", "--from", "2026-03-10", "--to", "2026-03-09", "-p", "A=UTC"]) == 2
    assert "strictly after" in capsys.readouterr().err


def test_cli_inspect_ics_matrix_and_check_dst(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sample_ics = tmp_path / "sample.ics"
    sample_ics.write_text(
        "\n".join(
            [
                "BEGIN:VCALENDAR",
                "VERSION:2.0",
                "BEGIN:VEVENT",
                "DTSTART:20260309T130000Z",
                "DTEND:20260309T143000Z",
                "END:VEVENT",
                "END:VCALENDAR",
            ]
        ),
        encoding="utf-8",
    )

    # inspect-ics JSON
    code = main(["inspect-ics", str(sample_ics), "--tz", "Asia/Karachi", "--format", "json"])
    assert code == 0
    inspected = json.loads(capsys.readouterr().out)
    assert inspected["count"] == 1
    assert inspected["busy_blocks"][0]["duration_minutes"] == 90

    # matrix
    code = main(
        [
            "matrix",
            "-p",
            "SF=America/Los_Angeles",
            "-p",
            "London=Europe/London",
            "-p",
            "Tokyo=Asia/Tokyo",
            "--date",
            "2026-03-09",
        ]
    )
    assert code == 0
    mat_out = capsys.readouterr().out
    assert "24-Hour UTC Availability Matrix for 2026-03-09" in mat_out
    assert "SF (America/Los_Angeles UTC-07:00)" in mat_out

    # check-dst JSON
    code = main(
        [
            "check-dst",
            "--tz",
            "America/Los_Angeles",
            "--tz",
            "Europe/London",
            "--tz",
            "Asia/Karachi",
            "--from",
            "2026-03-01",
            "--to",
            "2026-03-31",
            "--format",
            "json",
        ]
    )
    assert code == 0
    dst_data = json.loads(capsys.readouterr().out)
    assert len(dst_data["transitions"]) == 2
    assert {t["timezone"] for t in dst_data["transitions"]} == {
        "America/Los_Angeles",
        "Europe/London",
    }
