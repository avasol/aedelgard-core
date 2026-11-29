"""Acceptance tests for Job 3: harness/workspace_evidence.py (Tracks F3-F4, G3-G6, A10-A11)."""
from __future__ import annotations

import pytest


def test_f3_unified_evidence_index_and_f4_living_inheritance(tmp_path):
    from harness.workspace_evidence import LivingInheritanceStore, collect_evidence_index

    assert collect_evidence_index(tmp_path) == []          # a body with no records invents none
    import json
    (tmp_path / "config" / "evidence").mkdir(parents=True)
    (tmp_path / "config" / "evidence" / "one.json").write_text(json.dumps(
        {"id": "ev-real", "kind": "decision", "title": "A real record", "status": "verified",
         "artifact_ref": "git:HEAD", "ts": 1.0}), encoding="utf-8")
    records = collect_evidence_index(tmp_path)
    assert [r["id"] for r in records] == ["ev-real"]
    for r in records:
        assert set(r.keys()) >= {"id", "kind", "title", "status", "artifact_ref", "ts"}

    inh = LivingInheritanceStore(tmp_path)
    item = inh.add_item(
        title="Verify migration plan before publishing",
        kind="open_request",
        corridor="next_ui",
        evidence_ref="ev-01",
    )
    assert item["status"] == "proposed"
    assert len(inh.list_items(corridor="next_ui")) == 1
    assert len(inh.list_items(corridor="other")) == 0

    verified = inh.verify_item(item["id"])
    assert verified["status"] == "verified"

    inh.dismiss_item(item["id"])
    assert inh.list_items(corridor="next_ui") == []


def test_g4_activity_lease_registry_closes_i020():
    from harness.workspace_evidence import ActivityLeaseRegistry

    reg = ActivityLeaseRegistry()
    snap0 = reg.snapshot(now=100.0)
    assert snap0["busy"] is False
    assert snap0["whose_move"] == "user"
    assert snap0["discord"]["reaction"] == "✅"
    assert snap0["discord"]["typing"] is False

    reg.acquire("discord", "turn-1", ttl_sec=30, now=100.0)
    snap1 = reg.snapshot(now=110.0)
    assert snap1["busy"] is True
    assert snap1["whose_move"] == "mind"
    assert snap1["discord"]["reaction"] == "⏳"
    assert snap1["discord"]["typing"] is True

    # Heartbeat extends TTL
    reg.heartbeat("discord", "turn-1", seq=2, ttl_sec=30, now=125.0)
    assert reg.snapshot(now=145.0)["busy"] is True

    # Auto-expiry after TTL without explicit release (I-020 guarantee)
    expired = reg.snapshot(now=160.0)
    assert expired["busy"] is False
    assert expired["whose_move"] == "user"
    assert expired["discord"]["reaction"] == "✅"


def test_g3_skin_tokens_and_g6_a10_a11_workspace_posture(tmp_path):
    from harness.workspace_evidence import (
        default_skin_tokens,
        validate_skin_manifest,
        workspace_posture,
    )

    skin = default_skin_tokens()
    assert "--col-max" in skin["tokens"]
    assert "--card-gap" in skin["tokens"]
    res = validate_skin_manifest(skin)
    assert res["valid"] is True
    assert res["contrast_ratio"] >= 4.5
    assert len(res["sha256"]) == 64

    # Newborn mind -> temporal_index_zero is True, single mind -> show_mind_selector is False
    posture0 = workspace_posture(tmp_path, minds_count=1)
    assert posture0["temporal_index_zero"] is True
    assert posture0["show_mind_selector"] is False
    assert posture0["quiet_routine_logs"] is True
    assert len(posture0["quick_pills"]) == 3

    # Populated mind + multiple minds
    (tmp_path / "memory").mkdir(parents=True, exist_ok=True)
    (tmp_path / "memory" / "2026-11-11.md").write_text("entry", encoding="utf-8")
    posture1 = workspace_posture(tmp_path, minds_count=2)
    assert posture1["temporal_index_zero"] is False
    assert posture1["sediment"]["days_accrued"] >= 1
    assert posture1["show_mind_selector"] is True
