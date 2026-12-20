"""Acceptance tests for the 6-Drone Next UI Deepening & Live-Wiring Convoy.

Covers:
1. tower/static/next-ui-client.js — live fetch() client for /api/next-ui/* endpoints
2. harness/request_inspector_hook.py — live turn-assembly hook into RequestInspector & PromptStudioStore
3. harness/livery_picker.py — Track G3 Livery L4/L5/UI-6 skin picker, communal sha256 provenance & WCAG contrast guard
6. harness/mission_contract.py — Track E5 mission contract validator
"""
from __future__ import annotations

from pathlib import Path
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



def test_drone6_mission_contract_validator():
    from harness.mission_contract import validate_mission_contract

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
