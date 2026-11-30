"""Acceptance tests — E2: Sanitized scar extraction for Worker Drones (harness/scars.py)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import scars  # noqa: E402


def _write_scars(cfg_dir: Path, lines: list[str]) -> Path:
    cfg_dir.mkdir(parents=True, exist_ok=True)
    path = cfg_dir / "SCARS.md"
    body = "\n".join(lines)
    path.write_text(
        "# SCARS\n\n" + scars.BEGIN + "\n" + body + ("\n" if body else "") + scars.END + "\n",
        encoding="utf-8",
    )
    return path


def test_sanitize_for_drone_strips_incidents_and_keeps_first_sentence():
    scar = {
        "id": "S001",
        "date": "2026-09-20",
        "corridor": "alpha-proj",
        "text": (
            "Before trusting content that crosses a role/format boundary "
            "(tool_result -> API message) -> verify its SHAPE at the DESTINATION, "
            "not its shape at the source. A container stored as one shape silently "
            "becomes a lossy other. (3 incidents: e720a25 bridge-splat 2026-09-20, "
            "991f57b journal-replay-shape 2026-09-20)"
        ),
    }
    out = scars.sanitize_for_drone(scar)
    assert out.startswith("[S001] ")
    assert "verify its SHAPE at the DESTINATION" in out
    assert "A container stored" not in out
    assert "incidents" not in out.lower()
    assert "e720a25" not in out
    assert "\n" not in out and "\r" not in out


def test_sanitize_for_drone_strips_trailing_incident_parenthetical_without_period():
    scar = {
        "id": "S002",
        "text": "Before pushing a spec -> run the sanitizer test (4 incidents: 2026-10-18, 2026-10-25)",
    }
    out = scars.sanitize_for_drone(scar)
    assert out == "[S002] Before pushing a spec -> run the sanitizer test"


def test_sanitize_for_drone_redacts_secrets_and_collapses_newlines():
    scar = {
        "id": "S003",
        "text": "Before logging config -> scrub\ntokens like github_pat_1234567890ABCDEFGHIJKLMNOPQRST.",
    }
    out = scars.sanitize_for_drone(scar)
    assert "github_pat_1234567890" not in out
    assert "<REDACTED:" in out
    assert "\n" not in out and "\r" not in out


def test_sanitize_for_drone_respects_max_len_and_handles_empty():
    assert scars.sanitize_for_drone({"id": "S009", "text": "   "}) == ""
    long_text = "Before doing work -> " + ("x" * 300)
    out = scars.sanitize_for_drone({"id": "S004", "text": long_text}, max_len=80)
    assert len(out) <= 80
    assert out.endswith("…")


def test_scars_for_drone_filters_by_corridor_and_includes_unscoped(tmp_path):
    cfg = tmp_path / "config"
    _write_scars(cfg, [
        "- [S001 | promoted 2026-09-20 | corridor: core-app] Before crossing a boundary -> check destination shape. Extra prose. (3 incidents: abc)",
        "- [S002 | promoted 2026-09-25 | corridor: other-project] Before editing marketing copy -> verify live URL. (2 incidents: def)",
        "- [S003 | promoted 2026-10-01] Before trusting a green run -> check which tree ran. (1 incident: ghi)",
    ])
    # Matching corridor (with underscore/hyphen normalization) + unscoped S003; excludes other-project S002
    got = scars.scars_for_drone(config_dir=cfg, corridor="core_app")
    assert len(got) == 2
    assert got[0].startswith("[S001] Before crossing a boundary -> check destination shape.")
    assert got[1].startswith("[S003] Before trusting a green run -> check which tree ran.")
    assert all("other-project" not in line and "marketing copy" not in line for line in got)
    assert all("incidents" not in line.lower() for line in got)


def test_scars_for_drone_unscoped_only_when_no_corridor_active(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    _write_scars(cfg, [
        "- [S001 | promoted 2026-09-20 | corridor: core-app] Before crossing a boundary -> check shape.",
        "- [S002 | promoted 2026-10-01] Before committing -> run tests.",
    ])
    monkeypatch.setattr(scars, "_current_corridor", lambda: "")
    got = scars.scars_for_drone(config_dir=cfg)
    assert got == ["[S002] Before committing -> run tests."]


def test_scars_for_drone_missing_file_returns_empty(tmp_path):
    assert scars.scars_for_drone(config_dir=tmp_path / "nonexistent", corridor="core-app") == []
