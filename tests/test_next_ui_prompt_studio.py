"""Acceptance tests for Job 1: harness/prompt_studio.py (Track D1-D3, docs/SPEC_next_ui_sprint.md)."""
from __future__ import annotations

import pytest


def test_d1_prompt_layers_registry_order_and_locked_constitution(tmp_path):
    from harness.prompt_studio import PROMPT_LAYERS, PromptStudioStore

    assert len(PROMPT_LAYERS) == 11
    orders = [layer["order"] for layer in PROMPT_LAYERS]
    assert orders == list(range(1, 12))

    by_id = {layer["id"]: layer for layer in PROMPT_LAYERS}
    assert by_id["constitution"]["required"] is True
    assert by_id["constitution"]["locked"] is True
    assert by_id["constitution"]["cache_block"] == "stable"
    assert by_id["root_line"]["required"] is True
    assert by_id["root_line"]["locked"] is True
    assert by_id["daily_context"]["cache_block"] == "dynamic"

    store = PromptStudioStore(tmp_path)
    with pytest.raises(ValueError, match="Required"):
        store.stage_toggle("constitution", False)
    with pytest.raises(ValueError, match="Required"):
        store.stage_toggle("root_line", False)


def test_d3_prompt_studio_staging_apply_discard_and_filters(tmp_path):
    from harness.prompt_studio import PromptStudioStore

    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "config" / "SOUL.md").write_text("# Soul\nCalm and precise.", encoding="utf-8")
    (tmp_path / "config" / "MEMORY.md").write_text("# Memory\nKey facts.", encoding="utf-8")

    store = PromptStudioStore(tmp_path)
    initial = store.snapshot()
    assert initial["has_staged_changes"] is False
    assert len(initial["components"]) == 11
    assert len(initial["assembled_stack"]) == 11
    assert "does not disable underlying tool permissions" in initial["authority_warning"]

    # Stage exclusion of 'memory' and 'extensions'
    store.stage_toggle("memory", False)
    store.stage_toggle("extensions", False)
    staged = store.snapshot()
    assert staged["has_staged_changes"] is True
    assert staged["status_label"] == "Changes not applied"

    inc = store.list_components("included")
    exc = store.list_components("excluded")
    assert len(inc) == 9
    assert [c["id"] for c in exc] == ["extensions", "memory"]
    assert [s["step"] for s in staged["assembled_stack"]] == list(range(1, 10))

    # Discard reverts to all 11 included
    store.discard_changes()
    reverted = store.snapshot()
    assert reverted["has_staged_changes"] is False
    assert len(reverted["assembled_stack"]) == 11

    # Stage and apply persists to disk
    store.stage_toggle("memory", False)
    applied = store.apply_changes()
    assert applied["has_staged_changes"] is False
    assert applied["status_label"] == "Applied"

    reloaded = PromptStudioStore(tmp_path).snapshot()
    assert len(reloaded["assembled_stack"]) == 10
    excluded_ids = [c["id"] for c in reloaded["components"] if not c["included"]]
    assert excluded_ids == ["memory"]


def test_d2_request_inspector_three_levels_and_secret_masking(tmp_path):
    from harness.prompt_studio import RequestInspector

    insp = RequestInspector(tmp_path)
    state0 = insp.get_state(now=1000.0)
    assert state0["armed"] is False
    assert state0["levels"] == ["assembly_trace", "adapter_output", "provider_ack"]
    assert state0["capture"] is None

    insp.arm_next_turn(ttl_seconds=120, now=1000.0)
    assert insp.get_state(now=1050.0)["armed"] is True
    # Expired check
    assert insp.get_state(now=1200.0)["armed"] is False

    # Re-arm and record a turn containing secrets across the 3 distinct levels
    insp.arm_next_turn(ttl_seconds=120, now=2000.0)
    recorded = insp.record_turn(
        assembly_trace={"included": ["constitution", "soul"], "omitted": ["memory"], "secret": "aedk_secret12345"},
        adapter_output={"model": "claude-x", "headers": {"Authorization": "Bearer tok_abc987654"}},
        provider_ack={"status": 200, "request_id": "req_01", "api_key_echo": "sk-proj-999888777"},
        now=2010.0,
    )
    assert recorded["armed"] is False
    cap = recorded["capture"]
    assert cap is not None
    assert set(cap.keys()) >= {"assembly_trace", "adapter_output", "provider_ack", "captured_at"}
    dump = str(cap)
    assert "aedk_secret12345" not in dump
    assert "tok_abc987654" not in dump
    assert "sk-proj-999888777" not in dump
    assert "[REDACTED]" in dump
