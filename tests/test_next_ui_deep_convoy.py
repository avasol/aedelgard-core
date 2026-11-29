"""Acceptance tests for the 6-Drone Next UI Deepening & Live-Wiring Convoy.

Covers:
1. tower/static/next-ui-client.js — live fetch() client for /api/next-ui/* endpoints
2. harness/request_inspector_hook.py — live turn-assembly hook into RequestInspector & PromptStudioStore
3. harness/livery_picker.py — Track G3 Livery L4/L5/UI-6 skin picker, communal sha256 provenance & WCAG contrast guard
4. harness/discord_whose_move.py — Track G4 Discord 4-part whose-move surface (⏳->✅ reaction, DM status, footer chip, typing cadence)
5. harness/index_zero_welcome.py — Track G6 Temporal-Index-Zero welcome card & live SQLite/log sediment strata counter
6. harness/architect_benchmark.py — Track E5 One-Turn Architect contract validator & single-agent vs architect benchmark comparator
"""
from __future__ import annotations

from pathlib import Path
import sqlite3
import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_drone2_request_inspector_hook_records_turn_when_armed(tmp_path):
    from harness.request_inspector_hook import maybe_capture_turn
    from harness.prompt_studio import RequestInspector

    insp = RequestInspector(tmp_path)
    # When disarmed, maybe_capture_turn is a no-op returning False
    captured = maybe_capture_turn(
        tmp_path,
        system_blocks=["Constitution block", "Soul block"],
        messages=[{"role": "user", "content": "Hello"}],
        model="claude-x",
        provider_response={"id": "msg_123", "status": 200, "api_key": "sk-secret999"},
    )
    assert captured is False

    # Arm inspector and verify live turn capture masks secrets and disarms
    insp.arm_next_turn(ttl_seconds=300)
    captured2 = maybe_capture_turn(
        tmp_path,
        system_blocks=["Constitution block", "Bearer tok_secret888"],
        messages=[{"role": "user", "content": "Hello"}],
        model="claude-x",
        provider_response={"id": "msg_123", "status": 200, "api_key": "sk-secret999"},
    )
    assert captured2 is True
    state = RequestInspector(tmp_path).get_state()
    assert state["armed"] is False
    assert state["capture"] is not None
    raw = str(state["capture"])
    assert "sk-secret999" not in raw
    assert "tok_secret888" not in raw
    assert "[REDACTED]" in raw


def test_drone3_livery_picker_l4_l5_ui6_skins_and_communal_import(tmp_path):
    from harness.livery_picker import LiveryPickerStore

    store = LiveryPickerStore(tmp_path)
    skins = store.list_skins()
    ids = [s["id"] for s in skins]
    assert "obsidian-gold" in ids
    assert "starlight-silver" in ids
    assert "forest-moss" in ids

    selected = store.select_skin("starlight-silver")
    assert selected["active_skin"] == "starlight-silver"
    assert "--bg:" in selected["css_text"]
    assert "--col-max:" in selected["css_text"]

    # Communal skin import (L5): refuses low-contrast skin, accepts valid contrast with sha256
    with pytest.raises(ValueError, match="contrast"):
        store.import_communal_skin(
            {"id": "bad-contrast", "name": "Bad", "tokens": {"--bg": "#111111", "--ink": "#181818"}}
        )

    imported = store.import_communal_skin(
        {
            "id": "nordic-dawn",
            "name": "Nordic Dawn",
            "tokens": {
                "--bg": "#0a0908",
                "--panel": "#12100d",
                "--ink": "#f1ece2",
                "--amber": "#e8b878",
                "--col-max": "896px",
                "--card-gap": "22px",
                "--card-pad": "18px",
                "--body-lh": "1.8",
            },
        }
    )
    assert len(imported["sha256"]) == 64
    assert imported["contrast_ratio"] >= 4.5


def test_drone4_discord_whose_move_four_surfaces():
    from harness.discord_whose_move import format_discord_whose_move
    from harness.workspace_evidence import ActivityLeaseRegistry

    reg = ActivityLeaseRegistry()
    idle = format_discord_whose_move(reg.snapshot(now=100.0))
    assert idle["reaction"] == "✅"
    assert idle["typing"] is False
    assert "Your move" in idle["footer_chip"]
    assert "Ready" in idle["dm_status"]

    reg.acquire("discord", "turn-42", ttl_sec=60, now=100.0)
    reg.heartbeat("discord", "turn-42", seq=3, ttl_sec=60, now=105.0)
    busy = format_discord_whose_move(reg.snapshot(now=110.0))
    assert busy["reaction"] == "⏳"
    assert busy["typing"] is True
    assert "working" in busy["footer_chip"].lower() or "mind" in busy["footer_chip"].lower()
    assert busy["typing_refresh_seconds"] == 8


def test_drone5_index_zero_welcome_and_live_sqlite_sediment(tmp_path):
    from harness.index_zero_welcome import inspect_mind_sediment

    # Empty newborn mind -> temporal_index_zero True + welcome screen
    s0 = inspect_mind_sediment(tmp_path)
    assert s0["temporal_index_zero"] is True
    assert "no stranger's memories" in s0["welcome"]["body"].lower()
    assert s0["sediment"] == {"drawers": 0, "kg_facts": 0, "days_accrued": 0}

    # Populate SQLite knowledge_graph.sqlite3 + daily memory log
    (tmp_path / "memory").mkdir(parents=True, exist_ok=True)
    (tmp_path / "memory" / "2026-11-10.md").write_text("day 1", encoding="utf-8")
    (tmp_path / "memory" / "2026-11-11.md").write_text("day 2", encoding="utf-8")
    db_path = tmp_path / "knowledge_graph.sqlite3"
    conn = sqlite3.connect(str(db_path))
    conn.execute("CREATE TABLE triples (subject TEXT, predicate TEXT, object TEXT)")
    conn.execute("INSERT INTO triples VALUES ('a', 'b', 'c'), ('d', 'e', 'f')")
    conn.commit()
    conn.close()

    s1 = inspect_mind_sediment(tmp_path)
    assert s1["temporal_index_zero"] is False
    assert s1["sediment"]["kg_facts"] == 2
    assert s1["sediment"]["days_accrued"] == 2
    assert "2 KG facts" in s1["badge_label"]


def test_drone6_architect_benchmark_validator_and_comparator():
    from harness.architect_benchmark import compare_architect_runs, validate_mission_contract

    valid_contract = {
        "goal": "Prepare the next release",
        "decision": {"authority_note": "Authorizes local changes and checks. Publishing requires a separate decision."},
        "agreement": {
            "outcome": "A verified release candidate",
            "completion_checks": [{"id": "c1", "label": "Tests pass", "passed": True, "artifact_ref": "pytest:tests/"}],
            "spending_limit": {"spent": 0.18, "cap": 2.00, "pause_before_exceeding": True},
        },
    }
    res = validate_mission_contract(valid_contract)
    assert res["valid"] is True
    assert res["errors"] == []

    bad_contract = {
        "goal": "",
        "decision": {"authority_note": ""},
        "agreement": {
            "outcome": "",
            "completion_checks": [{"id": "c1", "label": "Fake pass", "passed": True, "artifact_ref": ""}],
            "spending_limit": {"spent": 0.0, "cap": 0.0},
        },
    }
    bad_res = validate_mission_contract(bad_contract)
    assert bad_res["valid"] is False
    assert len(bad_res["errors"]) >= 3

    cmp_res = compare_architect_runs(
        single_agent={"tokens": 48000, "usd": 0.42, "repairs": 3, "latency_sec": 95.0},
        architect={"tokens": 19000, "usd": 0.14, "repairs": 0, "latency_sec": 38.0},
    )
    assert cmp_res["winner"] == "architect"
    assert cmp_res["usd_saved"] == pytest.approx(0.28)
    assert cmp_res["repairs_delta"] == -3
