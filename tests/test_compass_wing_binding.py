"""Acceptance tests for Compass domain wing binding and automatic routing."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from harness import compass, palace


@pytest.fixture
def isolated_compass(tmp_path, monkeypatch):
    reg = tmp_path / "corridors.json"
    monkeypatch.setattr(compass, "_registry_path", lambda: reg)
    monkeypatch.setattr(compass, "_kg", lambda *a, **kw: None)
    return reg


def test_set_compass_records_normalized_wing_and_active_wing(isolated_compass):
    assert compass.active_wing() is None

    c = compass.set_compass("palace-upgrade", bearing="MemPalace 3.12", wing="Product Eng")
    assert c["wing"] == "product_eng"
    assert compass.active_wing() == "product_eng"

    # Dynamic per-turn Compass banner surfaces the active domain wing.
    block = compass.banner_text()
    assert block is not None
    assert "product_eng" in block


def test_set_compass_omitting_wing_keeps_legacy_schema_and_preserves_on_update(isolated_compass):
    c1 = compass.set_compass("general-work", bearing="initial")
    assert "wing" not in c1
    assert compass.active_wing() is None

    # Adding a wing on same-heading update sets it.
    c2 = compass.set_compass("general-work", bearing="updated", wing="operations")
    assert c2["wing"] == "operations"
    assert compass.active_wing() == "operations"

    # Re-updating bearing with wing=None preserves the existing wing.
    c3 = compass.set_compass("general-work", bearing="refined")
    assert c3["wing"] == "operations"
    assert compass.active_wing() == "operations"

    # Passing empty string explicitly clears the wing binding.
    c4 = compass.set_compass("general-work", wing="")
    assert "wing" not in c4
    assert compass.active_wing() is None


def test_clear_compass_clears_active_wing(isolated_compass):
    compass.set_compass("launch-prep", wing="growth")
    assert compass.active_wing() == "growth"

    compass.clear_compass("done")
    assert compass.active_wing() is None


def test_write_corridor_manifest_and_resolve_wing_precedence(isolated_compass, tmp_path):
    compass.set_compass("sprint-a", wing="engineering")
    batch = tmp_path / "batch_a"
    batch.mkdir()
    palace._write_corridor_manifest(batch)

    manifest = json.loads((batch / "_corridor").read_text(encoding="utf-8"))
    assert manifest["slug"] == "sprint_a"
    assert manifest["wing"] == "engineering"

    # Switch compass to a different wing later; batch manifest must still win for batch_a.
    compass.set_compass("sprint-b", wing="growth")
    assert palace._resolve_wing(batch_dir=batch) == "engineering"
    # Explicit wing always wins over both manifest and active compass.
    assert palace._resolve_wing(explicit="personal", batch_dir=batch) == "personal"
    # Without a batch manifest, active compass wing wins.
    assert palace._resolve_wing() == "growth"
    # When compass is cleared, falls back to DEFAULT_WING.
    compass.clear_compass("done")
    assert palace._resolve_wing() == palace.DEFAULT_WING


def test_mine_batch_dir_uses_resolved_wing_and_enqueues_it_on_failure(
    isolated_compass, tmp_path, monkeypatch
):
    compass.set_compass("launch", wing="growth")
    batch = tmp_path / "batch_mine"
    batch.mkdir()
    (batch / "note.md").write_text("Important launch decision.", encoding="utf-8")

    captured_args: list[list[str]] = []

    async def fake_run(args, timeout=None):
        captured_args.append(list(args))
        return (0, "ok", "")

    monkeypatch.setattr(palace, "_run_mempalace", fake_run)
    monkeypatch.setattr(palace, "_refresh_chroma_view", lambda: None)
    monkeypatch.setattr(palace, "_prune_stale_chroma_locks", lambda *a, **kw: 0)
    monkeypatch.setattr(palace, "_stamp_corridor_for_batch", lambda *a, **kw: 0)
    monkeypatch.setattr(palace.palace_provenance, "stamp_batch", lambda *a, **kw: 0)
    monkeypatch.setattr(palace, "flush_palace_hnsw_if_needed", lambda *a, **kw: None)
    monkeypatch.setattr(palace, "refresh_wake_up_cache", AsyncMock(return_value=None))

    ok = asyncio.run(palace.mine_batch_dir(batch, agent="goodnight"))
    assert ok is True
    assert captured_args
    wing_idx = captured_args[0].index("--wing")
    assert captured_args[0][wing_idx + 1] == "growth"

    # On failure, enqueue_failure receives the resolved wing (not hardcoded DEFAULT_WING).
    enqueued: list[dict] = []

    async def fake_fail(args, timeout=None):
        return (1, "", "boom")

    monkeypatch.setattr(palace, "_run_mempalace", fake_fail)
    monkeypatch.setattr(
        palace.mine_guard,
        "enqueue_failure",
        lambda root, bdir, diag, **kw: (enqueued.append(kw) or 1),
    )
    monkeypatch.setattr(palace, "_archive_root", lambda: tmp_path)

    ok_fail = asyncio.run(palace.mine_batch_dir(batch, agent="goodnight"))
    assert ok_fail is False
    assert enqueued and enqueued[0]["wing"] == "growth"


def test_remine_queued_forwards_wing(monkeypatch, tmp_path):
    seen: list[dict] = []

    async def fake_mine(batch_dir, **kw):
        seen.append(kw)
        return True

    monkeypatch.setattr(palace, "mine_batch_dir", fake_mine)
    ok = asyncio.run(palace._remine_queued(tmp_path, "goodnight", "ventures", "convos", "exchange"))
    assert ok is True
    assert seen and seen[0]["wing"] == "ventures"


def test_add_drawer_inherits_active_compass_wing(isolated_compass, tmp_path, monkeypatch):
    compass.set_compass("core-work", wing="product")
    monkeypatch.setattr(palace, "_archive_root", lambda: tmp_path)
    monkeypatch.setattr(palace, "_palace_path", lambda: str(tmp_path / "palace"))

    fast_calls: list[dict] = []

    def fake_fast_draw(path, wing, room, content, src_path, **kw):
        fast_calls.append({"wing": wing, "room": room})
        return True

    monkeypatch.setattr(palace, "_try_fast_draw", fake_fast_draw)
    monkeypatch.setattr(palace, "_write_corridor_manifest", lambda *a, **kw: None)
    monkeypatch.setattr(palace, "_stamp_corridor_for_batch", lambda *a, **kw: 0)
    monkeypatch.setattr(palace, "flush_palace_hnsw_if_needed", lambda *a, **kw: None)
    monkeypatch.setattr(palace, "refresh_wake_up_cache", AsyncMock(return_value=None))
    monkeypatch.setattr(palace.mine_guard, "probe_mine_lock", lambda *a, **kw: None)

    res = asyncio.run(palace.add_drawer("Architecture decision for wing routing.", room="decision"))
    assert "wing=`product`" in res
    assert fast_calls and fast_calls[0]["wing"] == "product"


def test_tools_compass_set_and_palace_add_drawer_pass_wing(isolated_compass, monkeypatch):
    from harness import tools

    # Tool schemas declare optional wing on compass_set.
    by_name = {t["name"]: t for t in tools.TOOLS}
    assert "wing" in by_name["compass_set"]["input_schema"]["properties"]

    added: list[dict] = []

    async def fake_add_drawer(**kw):
        added.append(kw)
        return f"Filed to palace: wing=`{kw.get('wing') or compass.active_wing() or 'agent'}`"

    monkeypatch.setattr(palace, "add_drawer", fake_add_drawer)

    async def _run():
        out_set = await tools.execute_tool(
            "compass_set",
            {"name": "docs-sprint", "bearing": "Refresh public docs", "wing": "growth"},
        )
        await asyncio.sleep(0)
        assert "growth" in out_set
        assert compass.active_wing() == "growth"

        # Calling palace_add_drawer without wing must pass wing=None (not 'agent').
        await tools.execute_tool(
            "palace_add_drawer",
            {"content": "Published updated docs.", "room": "milestone"},
        )

    asyncio.run(_run())
    # Last add_drawer call is the explicit palace_add_drawer call.
    assert added[-1]["wing"] is None


def test_tower_api_compass_accepts_and_returns_wing(isolated_compass):
    from flask import Flask
    from tower.app_controls import register_compass

    app = Flask(__name__)
    register_compass(app)
    client = app.test_client()

    resp = client.post(
        "/api/compass",
        json={"name": "roadmap-q1", "bearing": "Ship wing routing", "wing": "product"},
    )
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["current"]["wing"] == "product"
    assert compass.active_wing() == "product"


def test_compass_set_tool_empty_wing_keeps_binding_and_none_unbinds(isolated_compass, monkeypatch):
    from harness import tools

    monkeypatch.setattr(palace, "add_drawer", AsyncMock(return_value="Filed to palace: wing=`x`"))

    async def _run(inputs):
        await tools.execute_tool("compass_set", inputs)
        await asyncio.sleep(0)

    asyncio.run(_run({"name": "docs", "wing": "growth"}))
    asyncio.run(_run({"name": "docs", "bearing": "next", "wing": ""}))
    assert compass.active_wing() == "growth"
    asyncio.run(_run({"name": "docs", "wing": "None"}))
    assert compass.active_wing() is None


def test_explicit_and_manifest_wings_are_normalized(isolated_compass, tmp_path):
    assert palace._resolve_wing(explicit="Product") == "product"
    batch = tmp_path / "b"
    batch.mkdir()
    (batch / "_corridor").write_text(json.dumps({"slug": "s", "wing": "Ops Team"}), encoding="utf-8")
    assert palace._resolve_wing(batch_dir=batch) == "ops_team"


def test_tool_signal_labels_omitted_wing_with_the_bound_wing(isolated_compass):
    from harness import tool_signals

    compass.set_compass("core", wing="product")
    sig = tool_signals.signal_of("palace_add_drawer", {"content": "x"})
    assert sig["palace"]["wing"] == "product"
