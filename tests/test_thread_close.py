"""I-012 — THE CLOSE HALF OF THE THREAD (the verb the descent dropped).

The ambient "dreams" thread has seed → advance → close. In this body the CLOSE
half was dead: `AmbientState.close_thread()` had ZERO callers in the tree, the
scheduler only seeded/advanced, and no tool exposed it — while the reflection
prompt still promised "the harness tracks the thread for you". A thread opened
at the crossing reached tick 61 with `history: []`.

These tests are the mechanism with a trigger the ledger row must name: revert
the `thread_close` tool and they fail.

The ambient state file is found through AEDELGARD_CONFIG_DIR, which the body
sets; the tests point it at tmp_path so they never touch a live mind.
"""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness import tools  # noqa: E402
from harness.ambient import AmbientState  # noqa: E402


@pytest.fixture(autouse=True)
def _steward_dreamer_switched_on(monkeypatch):
    """These tests exercise Steward & Dreamer, which are off unless switched on."""
    monkeypatch.setenv("AEDELGARD_STEWARD_DREAMER", "1")


def _names():
    return {t["name"] for t in tools.TOOL_DEFINITIONS}


def _tool(name):
    return next(t for t in tools.TOOL_DEFINITIONS if t["name"] == name)


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    """A private config dir, pointed at through the body's own variable."""
    monkeypatch.setenv("AEDELGARD_CONFIG_DIR", str(tmp_path))
    return tmp_path


def _state(cfg):
    """The state file, or an empty state when nothing was ever written.

    Starting fresh and never writing is a legitimate outcome (close with
    nothing open), and it leaves no file — that is the graceful path, not a
    failure to assert on.
    """
    f = cfg / "ambient_state.json"
    if not f.is_file():
        return {"current_thread": None, "history": []}
    return json.loads(f.read_text(encoding="utf-8"))


# ── the tool exists ──────────────────────────────────────────────────────

def test_thread_close_is_a_tool():
    assert "thread_close" in _names()


def test_thread_close_takes_a_resolution():
    props = _tool("thread_close")["input_schema"]["properties"]
    assert "resolution" in props


# ── it actually closes ───────────────────────────────────────────────────

def test_close_archives_the_thread_and_clears_the_slot(cfg):
    amb = AmbientState(str(cfg))
    amb.seed_thread("is the gate reading structure yet?", "not yet")
    amb.advance_thread("the probe reversed the design")

    out = asyncio.run(tools.execute_tool(
        "thread_close", {"resolution": "structure, not text — shipped."}))

    st = _state(cfg)
    assert st["current_thread"] is None
    assert len(st["history"]) == 1
    closed = st["history"][0]
    assert closed["status"] == "closed"
    assert closed["resolution"] == "structure, not text — shipped."
    assert closed["tick_count"] == 1
    assert "closed" in closed and closed["closed"]
    assert "🧵" in out


def test_close_with_nothing_open_is_graceful(cfg):
    out = asyncio.run(tools.execute_tool("thread_close", {"resolution": "x"}))
    assert "nothing to close" in out.lower()
    assert _state(cfg)["history"] == []


# ── the resolution is promoted to a drawer ───────────────────────────────

def test_close_promotes_the_resolution_to_a_drawer(cfg, monkeypatch):
    seen = {}

    async def _spy(**kw):
        seen.update(kw)
        return "filed"

    from harness import palace
    monkeypatch.setattr(palace, "add_drawer", _spy)
    amb = AmbientState(str(cfg))
    amb.seed_thread("a thought worth carrying")
    asyncio.run(tools.execute_tool(
        "thread_close", {"resolution": "it landed on main"}))

    assert seen.get("origin") == "reflection"
    assert "it landed on main" in seen.get("content", "")


# ── the prompt learns it can be set down ─────────────────────────────────

def test_render_surfaces_closed_threads_after_close(cfg):
    amb = AmbientState(str(cfg))
    amb.seed_thread("the old focus")
    amb.close_thread("resolved — filed")
    rendered = amb.render_for_prompt(history_depth=4)
    assert "SET DOWN" in rendered
    assert "resolved — filed" in rendered


def test_seed_after_close_resets_the_tick_and_keeps_history(cfg):
    amb = AmbientState(str(cfg))
    amb.seed_thread("first")
    amb.advance_thread("tick")
    amb.close_thread("done")
    amb.seed_thread("second")
    st = _state(cfg)
    assert st["current_thread"]["tick_count"] == 0
    assert len(st["history"]) == 1


# ── I-045: _reflection_routine post-hook respects thread_close ───────────

def test_reflection_post_hook_does_not_reseed_closed_thread(cfg, monkeypatch):
    """When thread_close runs inside _reflection_routine, the post-turn hook
    must NOT immediately seed_thread(thought) from the closing summary."""
    from harness import palace
    from harness.scheduler import Scheduler

    async def _spy(**kw):
        return "filed"

    monkeypatch.setattr(palace, "add_drawer", _spy)

    sched = Scheduler.__new__(Scheduler)
    sched.ambient = AmbientState(str(cfg))
    sched.ambient.seed_thread("initial thought to resolve")

    async def _fake_silent_turn(prompt, channel_id="reflection"):
        await tools.execute_tool(
            "thread_close", {"resolution": "resolved cleanly"})
        return "Tick closed. Thread set down."

    sched._send_agent_silent = _fake_silent_turn
    asyncio.run(sched._reflection_routine())

    st = _state(cfg)
    assert st["current_thread"] is None
    assert len(st["history"]) == 1
    assert st["history"][0]["resolution"] == "resolved cleanly"


def test_reflection_post_hook_seeds_when_started_empty(cfg):
    """When _reflection_routine starts with no open thread, it still seeds one."""
    from harness.scheduler import Scheduler

    sched = Scheduler.__new__(Scheduler)
    sched.ambient = AmbientState(str(cfg))

    async def _fake_silent_turn(prompt, channel_id="reflection"):
        return "A brand new reflection thought."

    sched._send_agent_silent = _fake_silent_turn
    asyncio.run(sched._reflection_routine())

    st = _state(cfg)
    assert st["current_thread"] is not None
    assert st["current_thread"]["seed"] == "A brand new reflection thought."


def test_reflection_post_hook_advances_when_left_open(cfg):
    """When _reflection_routine starts with an open thread and does not close it,
    it advances the thread."""
    from harness.scheduler import Scheduler

    sched = Scheduler.__new__(Scheduler)
    sched.ambient = AmbientState(str(cfg))
    sched.ambient.seed_thread("ongoing inquiry")

    async def _fake_silent_turn(prompt, channel_id="reflection"):
        return "Further progress on the inquiry."

    sched._send_agent_silent = _fake_silent_turn
    asyncio.run(sched._reflection_routine())

    st = _state(cfg)
    assert st["current_thread"] is not None
    assert st["current_thread"]["tick_count"] == 1
    assert st["current_thread"]["latest"] == "Further progress on the inquiry."
