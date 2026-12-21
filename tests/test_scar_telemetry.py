"""Acceptance tests — E3 Scar Telemetry & 90-Day Half-Life Decay (harness/scars.py).

Verifies harness/scars.py::scar_telemetry(data_root, *, today=None, config_dir=None):
- Pure read, never writes, never raises on missing/corrupt files.
- Computes 90-day exponential half-life weight from last_fired (or promoted date
  when never fired): 0d -> 1.0, 90d -> 0.5, 180d -> 0.25.
- Auto-proposes "graft" when a scar fires >= 5 times in the last 7 days.
- Auto-proposes "retire" when a scar has been unfired for >= 90 days.
- Counts prevented faults (denied=True) and shadow catches (would_deny=True)
  from memory/adjudicator/*.jsonl rows with kind == "scar_predicate", ignoring
  normal Jev preflight/answer rows and corrupt JSON lines.
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import scars  # noqa: E402


def _write_scars(root: Path, lines: list[str]) -> None:
    cfg = root / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    header = "# Scar Tissue\n\n"
    (cfg / "SCARS.md").write_text(header + "\n".join(lines) + "\n", encoding="utf-8")


def _write_adj(root: Path, day: str, rows: list[dict | str]) -> None:
    adj_dir = root / "memory" / "adjudicator"
    adj_dir.mkdir(parents=True, exist_ok=True)
    lines = [r if isinstance(r, str) else json.dumps(r) for r in rows]
    (adj_dir / f"{day}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def _write_checks(root: Path, scar_ids: list[str], enabled: bool = True) -> None:
    cfg = root / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    rows = [{"scar_id": sid, "command_regex": "x", "check_cmd": ["true"], "enabled": enabled}
            for sid in scar_ids]
    (cfg / "scar_predicates.json").write_text(json.dumps({"predicates": rows}), encoding="utf-8")


def test_unchecked_scar_is_never_proposed_for_retirement(tmp_path):
    # No predicate can fire for S001, so 180 days of silence is no evidence.
    _write_scars(tmp_path, ["- [S001 | 2026-06-03 | 🧭 core] Trigger -> Check",
                            "- [S002 | 2026-06-03 | 🧭 core] Trigger -> Check"])
    _write_checks(tmp_path, ["S002"])
    tel = scars.scar_telemetry(tmp_path, today=date(2026, 11, 30))
    by_id = {s["id"]: s for s in tel["scars"]}
    assert by_id["S001"]["checked"] is False and by_id["S001"]["proposal"] is None
    assert by_id["S002"]["checked"] is True and by_id["S002"]["proposal"] == "retire"
    assert tel["proposals"]["retire"] == ["S002"]


def test_disabled_check_does_not_count(tmp_path):
    _write_scars(tmp_path, ["- [S001 | 2026-06-03 | 🧭 core] Trigger -> Check"])
    _write_checks(tmp_path, ["S001"], enabled=False)
    tel = scars.scar_telemetry(tmp_path, today=date(2026, 11, 30))
    assert tel["scars"][0]["checked"] is False
    assert tel["proposals"]["retire"] == []


def test_empty_data_root_returns_zeroed_telemetry(tmp_path):
    tel = scars.scar_telemetry(tmp_path, today=date(2026, 11, 30))
    assert tel["active_count"] == 0
    assert tel["cap"] == scars.MAX_SCARS
    assert tel["half_life_days"] == 90
    assert tel["graft_threshold_7d"] == 5
    assert tel["retire_threshold_days"] == 90
    assert tel["fires_total"] == 0
    assert tel["fires_7d"] == 0
    assert tel["denied_total"] == 0
    assert tel["would_deny_total"] == 0
    assert tel["proposals"] == {"graft": [], "retire": []}
    assert tel["scars"] == []


def test_half_life_decay_at_0_90_180_days(tmp_path):
    _write_scars(
        tmp_path,
        [
            "- [S001 | 2026-11-30 | 🧭 core] Trigger A -> Check A",
            "- [S002 | 2026-09-01 | 🧭 core] Trigger B -> Check B",
            "- [S003 | 2026-06-03 | 🧭 core] Trigger C -> Check C",
        ],
    )
    _write_checks(tmp_path, ["S001", "S002", "S003"])
    tel = scars.scar_telemetry(tmp_path, today=date(2026, 11, 30))
    by_id = {s["id"]: s for s in tel["scars"]}
    assert by_id["S001"]["days_since_activity"] == 0
    assert by_id["S001"]["half_life_weight"] == 1.0
    assert by_id["S001"]["proposal"] is None

    assert by_id["S002"]["days_since_activity"] == 90
    assert by_id["S002"]["half_life_weight"] == 0.5
    assert by_id["S002"]["proposal"] == "retire"

    assert by_id["S003"]["days_since_activity"] == 180
    assert by_id["S003"]["half_life_weight"] == 0.25
    assert by_id["S003"]["proposal"] == "retire"

    assert set(tel["proposals"]["retire"]) == {"S002", "S003"}
    assert tel["proposals"]["graft"] == []


def test_graft_proposal_when_5_or_more_fires_in_7_days(tmp_path):
    _write_scars(
        tmp_path,
        [
            "- [S004 | 2026-10-26 | 🧭 core] Before committing -> run privacy check",
            "- [S005 | 2026-11-02 | 🧭 core] Before trusting green -> verify tree",
        ],
    )
    # 5 fires for S004 within [2026-11-24 .. 2026-11-30] (last 7 days)
    # 1 older fire for S004 20 days ago (in 30d, outside 7d)
    # 4 fires for S005 within last 7 days (below threshold 5 -> no graft proposal)
    _write_adj(
        tmp_path,
        "2026-11-10",
        [
            {"ts": "2026-11-10T10:00:00+00:00", "kind": "scar_predicate", "scar_id": "S004", "denied": True, "would_deny": False},
        ],
    )
    _write_adj(
        tmp_path,
        "2026-11-28",
        [
            {"ts": "2026-11-28T09:00:00+00:00", "kind": "scar_predicate", "scar_id": "S004", "denied": True, "would_deny": False},
            {"ts": "2026-11-28T10:00:00+00:00", "kind": "scar_predicate", "scar_id": "S004", "denied": True, "would_deny": False},
            {"ts": "2026-11-28T11:00:00+00:00", "kind": "scar_predicate", "scar_id": "S004", "denied": False, "would_deny": True},
        ],
    )
    _write_adj(
        tmp_path,
        "2026-11-30",
        [
            {"ts": "2026-11-30T08:00:00+00:00", "kind": "scar_predicate", "scar_id": "S004", "denied": True, "would_deny": False},
            {"ts": "2026-11-30T09:00:00+00:00", "kind": "scar_predicate", "scar_id": "S004", "denied": True, "would_deny": False},
            {"ts": "2026-11-30T09:05:00+00:00", "kind": "scar_predicate", "scar_id": "S005", "denied": True, "would_deny": False},
            {"ts": "2026-11-30T09:06:00+00:00", "kind": "scar_predicate", "scar_id": "S005", "denied": True, "would_deny": False},
            {"ts": "2026-11-30T09:07:00+00:00", "kind": "scar_predicate", "scar_id": "S005", "denied": True, "would_deny": False},
            {"ts": "2026-11-30T09:08:00+00:00", "kind": "scar_predicate", "scar_id": "S005", "denied": False, "would_deny": True},
        ],
    )
    tel = scars.scar_telemetry(tmp_path, today=date(2026, 11, 30))
    by_id = {s["id"]: s for s in tel["scars"]}

    assert by_id["S004"]["fires_total"] == 6
    assert by_id["S004"]["fires_7d"] == 5
    assert by_id["S004"]["fires_30d"] == 6
    assert by_id["S004"]["denied_total"] == 5
    assert by_id["S004"]["would_deny_total"] == 1
    assert by_id["S004"]["last_fired"] == "2026-11-30"
    assert by_id["S004"]["proposal"] == "graft"

    assert by_id["S005"]["fires_7d"] == 4
    assert by_id["S005"]["proposal"] is None

    assert tel["proposals"]["graft"] == ["S004"]
    assert tel["proposals"]["retire"] == []
    assert tel["fires_total"] == 10
    assert tel["fires_7d"] == 9
    assert tel["denied_total"] == 8
    assert tel["would_deny_total"] == 2


def test_recent_fire_resets_unfired_clock_and_prevents_retirement(tmp_path):
    # Promoted > 180 days ago, but fired 5 days ago -> stays fresh, not retired
    _write_scars(
        tmp_path,
        ["- [S001 | 2026-05-01 | 🧭 core] Old scar still catching faults -> check"],
    )
    _write_adj(
        tmp_path,
        "2026-11-25",
        [{"ts": "2026-11-25T12:00:00+00:00", "kind": "scar_predicate", "scar_id": "S001", "denied": True, "would_deny": False}],
    )
    tel = scars.scar_telemetry(tmp_path, today=date(2026, 11, 30))
    s1 = tel["scars"][0]
    assert s1["last_fired"] == "2026-11-25"
    assert s1["days_since_activity"] == 5
    assert s1["half_life_weight"] > 0.9
    assert s1["proposal"] is None
    assert tel["proposals"]["retire"] == []


def test_ignores_non_predicate_adjudicator_rows_and_corrupt_json(tmp_path):
    _write_scars(tmp_path, ["- [S004 | 2026-11-20] Check privacy -> run test"])
    _write_adj(
        tmp_path,
        "2026-11-29",
        [
            "{not valid json",
            {"ts": "2026-11-29T10:00:00+00:00", "phase": "preflight", "mode": "shadow", "tier": "yellow"},
            {"ts": "2026-11-29T10:01:00+00:00", "phase": "answer", "tier": "red", "outcome": "allowed"},
            {"ts": "2026-11-29T10:02:00+00:00", "kind": "scar_predicate", "scar_id": "S004", "denied": True, "would_deny": False},
        ],
    )
    tel = scars.scar_telemetry(tmp_path, today=date(2026, 11, 30))
    assert tel["fires_total"] == 1
    assert tel["denied_total"] == 1
    assert tel["scars"][0]["fires_total"] == 1
