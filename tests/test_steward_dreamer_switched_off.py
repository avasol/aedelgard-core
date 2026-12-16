"""Steward & Dreamer are OFF unless AEDELGARD_STEWARD_DREAMER is set (2026-12-16).

Off means: no loop starts, no tick reaches the model, a Tower toggle changes
nothing and is not persisted, the Dreamer's tool is neither advertised nor
run, and the Tower does not show them. The persisted choices and
ambient_state.json are left as they were, so switching back on restores them.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from harness import steward_dreamer as sd


@pytest.fixture(autouse=True)
def _switched_off(monkeypatch):
    monkeypatch.delenv(sd.SWITCH_ENV, raising=False)


def _scheduler(tmp_path: Path, state: dict | None = None):
    from harness.scheduler import Scheduler
    cfg, mem = tmp_path / "config", tmp_path / "memory"
    cfg.mkdir(exist_ok=True)
    mem.mkdir(exist_ok=True)
    if state is not None:
        (cfg / "scheduler_state.json").write_text(json.dumps(state), encoding="utf-8")
    agent = SimpleNamespace(model="m", tools=[], palace=None, journal=None,
                            memory=SimpleNamespace(config_dir=str(cfg), memory_dir=str(mem), palace=None))
    return Scheduler(agent=agent, config_dir=str(cfg), memory_dir=str(mem)), cfg


def test_off_unless_the_switch_is_set(monkeypatch):
    assert sd.switched_on() is False
    for value in ("1", "true", "on"):
        monkeypatch.setenv(sd.SWITCH_ENV, value)
        assert sd.switched_on() is True
    monkeypatch.setenv(sd.SWITCH_ENV, "0")
    assert sd.switched_on() is False


def test_no_loop_starts_even_with_both_toggles_persisted_on(tmp_path):
    sched, _ = _scheduler(tmp_path, {"steward_enabled": True, "dreamer_enabled": True})

    async def go():
        sd.start_rhythm_loops(sched)
        sd.ensure_rhythm_loops(sched)
    asyncio.run(go())
    assert getattr(sched, "_steward_task", None) is None
    assert getattr(sched, "_reflection_task", None) is None


def test_no_tick_reaches_the_model(tmp_path):
    sched, _ = _scheduler(tmp_path)
    sched._send_agent_silent = AsyncMock(return_value="a thought")
    asyncio.run(sd.steward_routine(sched))
    asyncio.run(sd.reflection_routine(sched))
    sched._send_agent_silent.assert_not_awaited()


def test_a_toggle_changes_nothing_and_the_persisted_choice_waits(tmp_path, monkeypatch):
    saved = {"steward_enabled": False, "dreamer_enabled": True, "dreamer_model": "claude-haiku-5-5"}
    sched, cfg = _scheduler(tmp_path, saved)
    sched.set_rhythms(steward_enabled=True, dreamer_enabled=False, dreamer_model=None)
    assert (sched.steward_enabled, sched.dreamer_enabled, sched.dreamer_model) == (False, True, "claude-haiku-5-5")
    on_disk = json.loads((cfg / "scheduler_state.json").read_text(encoding="utf-8"))
    assert on_disk["dreamer_model"] == "claude-haiku-5-5"
    # Switched back on, the old choices are what the body runs.
    monkeypatch.setenv(sd.SWITCH_ENV, "1")
    again, _ = _scheduler(tmp_path)
    assert (again.steward_enabled, again.dreamer_enabled) == (False, True)
    assert again.get_status()["dreamer_model"] == "claude-haiku-5-5"


def test_status_does_not_report_them(tmp_path):
    sched, _ = _scheduler(tmp_path)
    st = sched.get_status()
    assert st["steward_dreamer"] is False
    assert not [k for k in st if k != "steward_dreamer"
                and any(w in k for w in ("steward", "dreamer", "reflection"))]


def test_the_dreamer_s_tool_is_hidden_and_refused(tmp_path, monkeypatch):
    from harness import tools
    from harness.ambient import AmbientState
    monkeypatch.setenv("AEDELGARD_CONFIG_DIR", str(tmp_path))
    assert "thread_close" not in {t["name"] for t in tools.visible_tool_definitions()}
    amb = AmbientState(str(tmp_path))
    amb.seed_thread("an open thought")
    out = asyncio.run(tools.execute_tool("thread_close", {"resolution": "x"}))
    assert out == sd.OFF_NOTE
    assert AmbientState(str(tmp_path)).get_thread() is not None   # left as it was


def test_readiness_names_the_scheduler_not_dreams():
    from harness import readiness
    loop = SimpleNamespace(is_running=lambda: True)
    r = readiness.check(palace_path=None, palace_off=True, scheduler=SimpleNamespace(_loop=loop),
                        tool_defs=[{}], disk_usage=lambda p: SimpleNamespace(total=100, used=10, free=90))
    assert [c["name"] for c in r["checks"]][1] == "scheduler"
    assert "dreams" not in r["summary"]


def test_tower_routes_and_pages_hide_them(tmp_path):
    from tower.app import create_tower
    agent = MagicMock(conversations={})
    agent.memory.config_dir = str(tmp_path)
    agent.memory.memory_dir = str(tmp_path / "memory")
    c = create_tower(agent=agent, scheduler=None).test_client()
    for path in ("/api/dreams", "/api/recall/dreams", "/api/scheduler/rhythms"):
        assert c.get(path).status_code == 404, path
    assert c.post("/api/scheduler/rhythms", json={"steward_enabled": True}).status_code == 404
    assert b"palace-dreams.js" not in c.get("/palace").data


def test_chat_page_carries_no_steward_or_dreamer(tmp_path, monkeypatch):
    from flask import Flask, render_template
    root = Path(__file__).resolve().parent.parent / "tower"
    app = Flask(__name__, template_folder=str(root / "templates"), static_folder=str(root / "static"))
    with app.test_request_context("/chat"):
        off = render_template("chat.html", steward_dreamer=False)
        on = render_template("chat.html", steward_dreamer=True)
    for html, shown in ((off, False), (on, True)):
        assert ("Steward &amp; Dreamer" in html) is shown
        assert ('id="aspDreams"' in html) is shown
        assert ('id="dreamOvl"' in html) is shown
        assert ('data-steward-dreamer="on"' in html) is shown
    assert ">Heartbeat</button>" in off
