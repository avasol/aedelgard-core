"""Acceptance tests for the Steward vs Dreamer split.

Separates silent operational housekeeping (Steward) from off-duty reflection
threads (Dreamer):
  1. Distinct schedules (`STEWARD_TIMES` vs `REFLECTION_TIMES`, disjoint slots).
  2. Independent persisted toggles (`steward_enabled`, `dreamer_enabled`) in
     `scheduler_state.json`, with env defaults (`AEDELGARD_STEWARD`,
     `AEDELGARD_REFLECTION`) and runtime `set_rhythms(...)`.
  3. Steward runs on `channel_id="steward"` with a bounded maintenance prompt
     and NEVER mutates `ambient_state.json` (dream threads stay pure).
  4. Dreamer runs on `channel_id="reflection"`, explicitly stays off-duty from
     routine housekeeping (delegating chores to Steward), retains the bounded
     window/ceiling commit discipline, and updates `ambient_state.json`.
  5. Tower API: `GET /api/scheduler` reports both rhythms + next slots;
     `POST /api/scheduler/rhythms` toggles either/both and rejects invalid
     payloads; `GET /api/dreams` reflects `dreamer_enabled` while NEVER
     leaking dream content.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


@pytest.fixture(autouse=True)
def _steward_dreamer_switched_on(monkeypatch):
    """These tests exercise Steward & Dreamer, which are off unless switched on."""
    monkeypatch.setenv("AEDELGARD_STEWARD_DREAMER", "1")


def _run(coro):
    return asyncio.run(coro)


def _make_agent(tmp_path: Path):
    cfg = tmp_path / "config"
    mem = tmp_path / "memory"
    cfg.mkdir(exist_ok=True)
    mem.mkdir(exist_ok=True)
    return SimpleNamespace(
        model="test-model",
        tools=[],
        memory=SimpleNamespace(
            config_dir=str(cfg),
            memory_dir=str(mem),
            palace=None,
        ),
        palace=None,
        journal=None,
    ), cfg, mem


def test_steward_and_dreamer_have_disjoint_schedules():
    from harness import scheduler as s

    assert hasattr(s, "STEWARD_TIMES"), "STEWARD_TIMES must be defined"
    assert len(s.STEWARD_TIMES) >= 1
    assert set(s.STEWARD_TIMES).isdisjoint(set(s.REFLECTION_TIMES)), (
        f"Steward {s.STEWARD_TIMES} and Dreamer {s.REFLECTION_TIMES} must run on separate slots"
    )


def test_rhythms_default_env_and_persist_across_reload(tmp_path, monkeypatch):
    from harness.scheduler import Scheduler

    monkeypatch.delenv("AEDELGARD_STEWARD", raising=False)
    monkeypatch.delenv("AEDELGARD_REFLECTION", raising=False)
    agent, cfg, mem = _make_agent(tmp_path)

    sched = Scheduler(agent, config_dir=str(cfg), memory_dir=str(mem))
    assert sched.steward_enabled is True
    assert sched.dreamer_enabled is True

    sched.set_rhythms(steward_enabled=False)
    assert sched.steward_enabled is False
    assert sched.dreamer_enabled is True

    # Reload from disk: persisted toggle must survive restart
    sched2 = Scheduler(agent, config_dir=str(cfg), memory_dir=str(mem))
    assert sched2.steward_enabled is False
    assert sched2.dreamer_enabled is True

    sched2.set_rhythms(steward_enabled=True, dreamer_enabled=False)
    sched3 = Scheduler(agent, config_dir=str(cfg), memory_dir=str(mem))
    assert sched3.steward_enabled is True
    assert sched3.dreamer_enabled is False


def test_env_opt_out_applies_when_state_unset(tmp_path, monkeypatch):
    from harness.scheduler import Scheduler

    monkeypatch.setenv("AEDELGARD_STEWARD", "0")
    monkeypatch.setenv("AEDELGARD_REFLECTION", "0")
    agent, cfg, mem = _make_agent(tmp_path)

    sched = Scheduler(agent, config_dir=str(cfg), memory_dir=str(mem))
    assert sched.steward_enabled is False
    assert sched.dreamer_enabled is False


def test_steward_routine_is_isolated_from_ambient_dreams(tmp_path):
    from harness.scheduler import Scheduler

    agent, cfg, mem = _make_agent(tmp_path)
    sched = Scheduler(agent, config_dir=str(cfg), memory_dir=str(mem))
    captured = {}

    async def fake_silent(prompt, channel_id="reflection"):
        captured["prompt"] = prompt
        captured["channel_id"] = channel_id
        return "Verified 17/17 vault seals and ledger parity."

    sched._send_agent_silent = fake_silent
    _run(sched._steward_routine())

    assert captured["channel_id"] == "steward"
    assert "[SYSTEM:STEWARD]" in captured["prompt"]
    assert "commit" in captured["prompt"].lower()
    # Steward housekeeping must NEVER seed or mutate ambient dream threads
    assert sched.ambient.get_thread() is None
    assert not (cfg / "ambient_state.json").exists()


def test_dreamer_routine_is_off_duty_from_chores_and_updates_ambient(tmp_path):
    from harness.scheduler import Scheduler

    agent, cfg, mem = _make_agent(tmp_path)
    sched = Scheduler(agent, config_dir=str(cfg), memory_dir=str(mem))
    captured = {}

    async def fake_silent(prompt, channel_id="reflection"):
        captured["prompt"] = prompt
        captured["channel_id"] = channel_id
        return "What does it mean for a mind to wake empty and earn its voice?"

    sched._send_agent_silent = fake_silent
    _run(sched._reflection_routine())

    assert captured["channel_id"] == "reflection"
    low = captured["prompt"].lower()
    assert "steward" in low, "Dreamer prompt should clarify that routine housekeeping belongs to the Steward"
    assert "commit" in low and ("ceiling" in low or "window" in low)
    assert "if you build something" not in low, "Operational build framing belongs to Steward, not Dreamer"
    cur = sched.ambient.get_thread()
    assert cur is not None
    assert "wake empty" in cur["latest"]


def test_scheduler_status_and_rhythms_api_endpoints(tmp_path):
    from harness.scheduler import Scheduler
    from tower.app import create_tower

    agent, cfg, mem = _make_agent(tmp_path)
    (cfg / "ambient_state.json").write_text(
        json.dumps({"history": [{"seed": "PRIVATE-DREAM-TEXT"}], "current_thread": None}),
        encoding="utf-8",
    )
    sched = Scheduler(agent, config_dir=str(cfg), memory_dir=str(mem))
    app = create_tower(agent=agent, scheduler=sched)
    client = app.test_client()

    # GET /api/scheduler reports both Steward and Dreamer state + schedules
    r = client.get("/api/scheduler")
    assert r.status_code == 200
    st = r.get_json()
    assert st["steward_enabled"] is True
    assert st["dreamer_enabled"] is True
    assert "steward_times" in st and st["steward_times"]
    assert "dreamer_times" in st and st["dreamer_times"]
    assert "steward_next_at" in st
    assert "dreamer_next_at" in st

    # POST /api/scheduler/rhythms toggles independently
    r2 = client.post("/api/scheduler/rhythms", json={"steward_enabled": False})
    assert r2.status_code == 200
    st2 = r2.get_json()
    assert st2["steward_enabled"] is False
    assert st2["dreamer_enabled"] is True

    # Toggle Dreamer off -> /api/dreams reflects enabled=False and STILL leaks zero content
    r3 = client.post("/api/scheduler/rhythms", json={"dreamer_enabled": False})
    assert r3.status_code == 200
    assert r3.get_json()["dreamer_enabled"] is False

    dr = client.get("/api/dreams")
    assert dr.status_code == 200
    dj = dr.get_json()
    assert dj["enabled"] is False
    assert dj["next_at"] is None
    assert dj["count"] == 1
    assert "PRIVATE-DREAM-TEXT" not in dr.get_data(as_text=True)

    # Toggle Dreamer back on -> /api/dreams reflects enabled=True
    r4 = client.post("/api/scheduler/rhythms", json={"dreamer_enabled": True})
    assert r4.status_code == 200
    assert client.get("/api/dreams").get_json()["enabled"] is True

    # Invalid payloads rejected with 400
    assert client.post("/api/scheduler/rhythms", json={}).status_code == 400
    assert client.post("/api/scheduler/rhythms", json={"steward_enabled": "yes"}).status_code == 400


def test_tower_rhythms_route_and_dreams_with_fake_scheduler(tmp_path):
    """Independent API contract test for tower/app.py using a stub scheduler."""
    from tower.app import create_tower

    agent, cfg, _ = _make_agent(tmp_path)
    (cfg / "ambient_state.json").write_text(
        json.dumps({"history": [{"seed": "SECRET-THREAD-2"}], "current_thread": None}),
        encoding="utf-8",
    )

    class _FakeScheduler:
        def __init__(self):
            self.steward_enabled = True
            self.dreamer_enabled = True

        def set_rhythms(self, steward_enabled=None, dreamer_enabled=None):
            if steward_enabled is not None:
                self.steward_enabled = steward_enabled
            if dreamer_enabled is not None:
                self.dreamer_enabled = dreamer_enabled

        def get_status(self):
            return {
                "steward_enabled": self.steward_enabled,
                "dreamer_enabled": self.dreamer_enabled,
            }

    fake = _FakeScheduler()
    app = create_tower(agent=agent, scheduler=fake)
    client = app.test_client()

    r = client.post("/api/scheduler/rhythms", json={"steward_enabled": False})
    assert r.status_code == 200 and r.get_json()["steward_enabled"] is False

    r2 = client.post("/api/scheduler/rhythms", json={"dreamer_enabled": False})
    assert r2.status_code == 200 and r2.get_json()["dreamer_enabled"] is False
    dr = client.get("/api/dreams")
    assert dr.status_code == 200
    assert dr.get_json()["enabled"] is False
    assert dr.get_json()["next_at"] is None
    assert "SECRET-THREAD-2" not in dr.get_data(as_text=True)

    assert client.post("/api/scheduler/rhythms", json={}).status_code == 400
    assert client.post("/api/scheduler/rhythms", json={"dreamer_enabled": 1}).status_code == 400

