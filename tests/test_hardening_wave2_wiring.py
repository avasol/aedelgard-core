"""Acceptance tests for Wave 2 wiring (SPEC_150k_boot_and_wal_hardening.md §2.6).

Covers:
  1. harness/agent.py:
     - _initial_model() unwraps FallbackProvider (_rungs[0].model or primary
       provider's default_model) while keeping rung-less fallback back-compat.
     - _maybe_rollover() logs unexpected exceptions at WARNING (not DEBUG).
     - _trim_history() invokes compaction.maybe_auto_compact_for_trim() before
       token-budget front-cutting, avoiding drops when middle compaction frees
       enough room.
  2. tower/app.py:
     - _switch_model() calls boot_ring_guard.record_known(data_root, ring,
       store, dotenv_path) after _ring_save(...) so subsequent boots never
       raise false-positive keyring malfunction alerts.
  3. harness/palace.py:
     - mine_batch_dir() invokes palace_hnsw_guard.flush_palace_hnsw_if_needed()
       via asyncio.to_thread after corridor stamping on a clean mine.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import os
from pathlib import Path
from types import SimpleNamespace


# ── 1. harness/agent.py ──────────────────────────────────────────────────────

def test_initial_model_unwraps_fallback_provider_rung_model():
    from harness.agent import _initial_model

    rung0 = SimpleNamespace(
        model="gemini-4-neon",
        get=lambda: SimpleNamespace(name="gemini", default_model="gemini-3.1-pro"),
    )
    fb = SimpleNamespace(name="fallback", default_model=None, _rungs=[rung0])
    assert _initial_model(None, "claude-sonnet-5", fb) == "gemini-4-neon"
    assert _initial_model(None, "", fb) == "gemini-4-neon"
    assert _initial_model("explicit-id", "claude-sonnet-5", fb) == "explicit-id"


def test_initial_model_unwraps_fallback_primary_default_model():
    from harness.agent import _initial_model

    primary = SimpleNamespace(name="gemini", default_model="gemini-3.1-pro-preview")
    rung0 = SimpleNamespace(model=None, get=lambda: primary)
    fb = SimpleNamespace(name="fallback", default_model=None, _rungs=[rung0])
    assert _initial_model(None, "claude-sonnet-5", fb) == "gemini-3.1-pro-preview"
    assert _initial_model(None, None, fb) == "gemini-3.1-pro-preview"


def test_maybe_rollover_logs_warning_on_exception(monkeypatch, caplog):
    from harness.agent import GaladrielAgent
    from harness import rollover

    def _boom():
        raise RuntimeError("rollover probe boom")

    monkeypatch.setattr(rollover, "enabled", _boom)

    ag = GaladrielAgent.__new__(GaladrielAgent)
    ag.conversations = {"c1": [{"role": "user", "content": "hi"}]}
    with caplog.at_level(logging.WARNING, logger="aedelgard.agent"):
        assert ag._maybe_rollover("c1") is None
    assert any(
        r.levelno >= logging.WARNING and "rollover failed" in r.getMessage()
        for r in caplog.records
    ), [r.getMessage() for r in caplog.records]


def test_trim_history_auto_compacts_before_cutting_messages():
    from harness.agent import GaladrielAgent

    ag = GaladrielAgent.__new__(GaladrielAgent)
    ag.history_token_budget = 6_000
    ag.history_max_messages = 1_000

    big_payload = ("Line of verbose tool output describing module state. " * 500).strip()
    msgs = [
        {"role": "user", "content": "start task"},
        {
            "role": "assistant",
            "content": [{"type": "tool_use", "id": "tu_1", "name": "run_shell", "input": {}}],
        },
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "tu_1", "content": big_payload}
            ],
        },
    ]
    # Append 20 fresh short messages so tu_1 sits outside the fresh tail
    for i in range(10):
        msgs.append({"role": "user", "content": f"step {i}"})
        msgs.append({"role": "assistant", "content": f"ok {i}"})

    orig_len = len(msgs)
    ag._trim_history(msgs)

    # Auto middle-compaction should have shrunk tu_1 enough to fit under 6,000
    # tokens WITHOUT cutting messages from the front.
    assert len(msgs) == orig_len
    assert msgs[0] == {"role": "user", "content": "start task"}
    tr_text = msgs[2]["content"][0]["content"]
    assert tr_text.startswith("[AUTO-COMPACTED ")


# ── 2. tower/app.py ──────────────────────────────────────────────────────────

def test_switch_model_records_known_ring_identity(tmp_path, monkeypatch):
    from harness import boot_ring_guard, local_keyring as lk
    from tower.app import create_tower

    monkeypatch.setattr(os, "environ", dict(os.environ))
    dotenv = tmp_path / ".env"
    dotenv.write_text("AGENT_PROVIDER=gemini\n", encoding="utf-8")
    ring = {
        "_active": "gemini",
        "gemini": {"key": "synthetic-key", "model": "gemini-3.1-pro"},
    }
    lk.save(str(dotenv), ring)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(dotenv))
    monkeypatch.setenv("AGENT_PROVIDER", "gemini")
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.delenv("AGENT_MODEL_FALLBACKS", raising=False)

    # Seed initial boot record with the old model
    boot_ring_guard.check(tmp_path, ring, "local", str(dotenv))

    recorded: list[tuple] = []
    orig_record_known = boot_ring_guard.record_known

    def _spy(data_root, r, store, dp):
        recorded.append((Path(data_root), dict(r), store, str(dp)))
        return orig_record_known(data_root, r, store, dp)

    monkeypatch.setattr(boot_ring_guard, "record_known", _spy)

    catalogue = {
        "models": [
            {"id": "gemini-3.1-pro", "provider": "google", "context_window": 200_000},
            {"id": "gemini-4-neon", "provider": "google", "context_window": 200_000},
        ]
    }
    monkeypatch.setattr(
        "urllib.request.urlopen",
        lambda *a, **kw: io.BytesIO(json.dumps(catalogue).encode()),
    )
    monkeypatch.setattr(
        "harness.providers.make_provider",
        lambda vendor: SimpleNamespace(name=vendor, default_model="gemini-4-neon"),
    )

    agent = SimpleNamespace(
        provider=SimpleNamespace(name="gemini"),
        model="gemini-3.1-pro",
        context_window=200_000,
        history_token_budget=140_000,
        memory=SimpleNamespace(memory_dir=str(tmp_path / "memory")),
    )
    app = create_tower(agent=agent, scheduler=None)
    app.config["TESTING"] = True
    client = app.test_client()

    resp = client.post("/api/model", json={"id": "gemini-4-neon", "provider": "google"})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert len(recorded) == 1
    rec_root, rec_ring, rec_store, rec_dotenv = recorded[0]
    assert rec_root == tmp_path.resolve()
    assert rec_store == "local"
    assert rec_dotenv == str(dotenv)
    assert rec_ring["gemini"]["model"] == "gemini-4-neon"

    # A subsequent boot check with the switched ring must be unchanged (no malfunction)
    check_res = boot_ring_guard.check(tmp_path, rec_ring, "local", str(dotenv))
    assert check_res["status"] == "same"


# ── 3. harness/palace.py ─────────────────────────────────────────────────────

def test_mine_batch_dir_invokes_flush_palace_hnsw_after_corridor_stamp(tmp_path, monkeypatch):
    from harness import palace, palace_hnsw_guard

    batch = tmp_path / "batch"
    batch.mkdir()
    (batch / "note.md").write_text("hello world\n", encoding="utf-8")

    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    monkeypatch.setenv("MEMPALACE_PATH", str(palace_dir))

    order: list[str] = []

    monkeypatch.setattr(palace.mine_guard, "preflight", lambda _p: None)

    async def _fake_guarded_mine(_once, label=""):
        return SimpleNamespace(kind="ok", human=lambda: "ok")

    monkeypatch.setattr(palace.mine_guard, "guarded_mine", _fake_guarded_mine)
    monkeypatch.setattr(palace, "_refresh_chroma_view", lambda: order.append("refresh"))
    monkeypatch.setattr(
        palace,
        "_stamp_corridor_for_batch",
        lambda b, sp=None: order.append("stamp"),
    )
    monkeypatch.setattr(
        palace_hnsw_guard,
        "flush_palace_hnsw_if_needed",
        lambda p=None, **kw: (order.append(f"flush:{p}"), {"flushed": False})[1],
    )
    if hasattr(palace, "flush_palace_hnsw_if_needed"):
        monkeypatch.setattr(
            palace,
            "flush_palace_hnsw_if_needed",
            lambda p=None, **kw: (order.append(f"flush:{p}"), {"flushed": False})[1],
        )

    async def _noop_wake():
        return None

    monkeypatch.setattr(palace, "refresh_wake_up_cache", _noop_wake)

    ok = asyncio.run(palace.mine_batch_dir(batch, agent="test"))
    assert ok is True
    assert "stamp" in order
    flush_entries = [e for e in order if e.startswith("flush:")]
    assert len(flush_entries) == 1, order
    assert order.index("stamp") < order.index(flush_entries[0])
    assert flush_entries[0] == f"flush:{palace_dir}"
