"""Slice 5, THE BELL: background dispatch, the completion marker, the watch (docs/SPEC_drone.md §5)."""
import asyncio
import json
import sys
import threading
import time

import pytest

from harness import commands as cm
from harness import drone_room
from harness import drone_service as ds
from tests.test_drone_service import _proj, setup  # noqa: F401  (fixture re-used)


def _good(proj, **extra):
    return {"path": str(proj), "task": "Make add add.", "test_cmd": [sys.executable, "check_calc.py"],
            "protected": ["check_calc.py"], **extra}


def _wait_for(pred, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def _markers(data):
    d = data / "drone" / "done"
    return sorted(d.glob("*.json")) if d.exists() else []


def _blocking_run_job(gate, result=None, exc=None):
    def fake(job, *a, **k):
        gate.wait(10)
        if exc is not None:
            raise exc
        return dict(result or {"verdict": "pass", "stop_reason": "finished", "steps": 1, "usd": 0.0}, id=job["id"])
    return fake


# ── 5.1 background dispatch ────────────────────────────────────────────────

def test_default_dispatch_stays_synchronous_and_writes_no_marker(setup, tmp_path):
    data, _ = setup()
    ds.qualify(trial=False)
    out = ds.dispatch(_good(_proj(tmp_path)))
    assert "Drone verdict: pass" in out
    assert _markers(data) == []


def test_background_returns_at_once_then_rings(setup, tmp_path, monkeypatch):
    data, _ = setup()
    ds.qualify(trial=False)
    gate = threading.Event()
    monkeypatch.setattr(drone_room, "run_job", _blocking_run_job(gate))
    t0 = time.time()
    out = ds.dispatch(_good(_proj(tmp_path), background=True))
    assert time.time() - t0 < 5
    assert "dispatched in the background" in out and "m1" in out
    assert "woken" in out
    assert _markers(data) == []            # still running
    gate.set()
    assert _wait_for(lambda: len(_markers(data)) == 1)
    m = json.loads(_markers(data)[0].read_text())
    assert m["id"] in out
    assert m["verdict"] == "pass" and m["model"] == "m1"
    assert "Drone verdict: pass" in m["text"]
    assert m["ended_at"]


def test_background_real_job_marker_carries_the_patch(setup, tmp_path):
    data, _ = setup()
    ds.qualify(trial=False)
    ds.dispatch(_good(_proj(tmp_path), background=True))
    assert _wait_for(lambda: len(_markers(data)) == 1)
    m = json.loads(_markers(data)[0].read_text())
    assert m["verdict"] == "pass"
    assert "+    return a + b" in m["text"]
    assert not list((data / "drone" / "done").glob("*.tmp"))       # atomic: no leftovers


def test_refusals_stay_synchronous_and_leave_no_marker(setup, tmp_path):
    data, _ = setup()                      # not qualified
    out = ds.dispatch(_good(_proj(tmp_path), background=True))
    assert "qualif" in out.lower() and "background" not in out.lower()
    time.sleep(0.3)
    assert _markers(data) == []


# ── 5.2 every end is written ───────────────────────────────────────────────

def test_exception_in_the_job_becomes_an_error_marker(setup, tmp_path, monkeypatch):
    data, _ = setup()
    ds.qualify(trial=False)
    gate = threading.Event(); gate.set()
    monkeypatch.setattr(drone_room, "run_job", _blocking_run_job(gate, exc=RuntimeError("boom")))
    ds.dispatch(_good(_proj(tmp_path), background=True))
    assert _wait_for(lambda: len(_markers(data)) == 1)
    m = json.loads(_markers(data)[0].read_text())
    assert m["verdict"] == "error"
    assert "RuntimeError" in m["text"] and "boom" in m["text"]


def test_refusal_inside_the_room_becomes_a_refused_marker(setup, tmp_path, monkeypatch):
    data, _ = setup()
    ds.qualify(trial=False)
    gate = threading.Event(); gate.set()
    monkeypatch.setattr(drone_room, "run_job",
                        _blocking_run_job(gate, exc=drone_room.DroneRefusal("no tests found")))
    ds.dispatch(_good(_proj(tmp_path), background=True))
    assert _wait_for(lambda: len(_markers(data)) == 1)
    m = json.loads(_markers(data)[0].read_text())
    assert m["verdict"] == "refused"
    assert "no tests found" in m["text"]


def test_default_parallel_cap_is_24(monkeypatch):
    monkeypatch.delenv("AEDELGARD_DRONE_MAX_PARALLEL", raising=False)
    assert ds._max_parallel() == ds.DEFAULT_MAX_PARALLEL == 24


def test_parallel_cap_refuses_instead_of_queueing(setup, tmp_path, monkeypatch):
    data, _ = setup()
    ds.qualify(trial=False)
    monkeypatch.setenv("AEDELGARD_DRONE_MAX_PARALLEL", "1")
    gate = threading.Event()
    monkeypatch.setattr(drone_room, "run_job", _blocking_run_job(gate))
    proj = _proj(tmp_path)
    first = ds.dispatch(_good(proj, background=True))
    assert "dispatched in the background" in first
    second = ds.dispatch(_good(proj, background=True))
    assert "refused" in second.lower() and "1" in second
    gate.set()
    assert _wait_for(lambda: len(_markers(data)) == 1)
    time.sleep(0.3)
    assert len(_markers(data)) == 1        # the refused one never ran


# ── 5.3 the watch ──────────────────────────────────────────────────────────

def _write_marker(data, jid, verdict="pass"):
    d = data / "drone" / "done"; d.mkdir(parents=True, exist_ok=True)
    (d / f"{jid}.json").write_text(json.dumps({"id": jid, "model": "m1", "verdict": verdict,
                                               "text": f"Drone verdict: {verdict} for {jid}"}))


def test_bell_rings_once_for_many_and_retries_a_failed_send(setup):
    from harness.scheduler import Scheduler
    data, _ = setup()
    _write_marker(data, "aaa111")
    _write_marker(data, "bbb222", "fail")
    calls = []
    results = iter([False, True])          # first send fails → retried next tick

    class S:
        async def _send_agent_message(self, prompt, channel_id):
            calls.append((prompt, channel_id))
            return next(results, True)

    asyncio.run(Scheduler._drone_bell_loop(S(), first_delay=0, interval=0, max_ticks=3))
    assert len(calls) == 2                 # one prompt per tick, never one per job
    for prompt, channel in calls:
        assert channel == "drone"
        assert prompt.startswith("[SYSTEM:DRONE_DONE]")
        assert "aaa111" in prompt and "bbb222" in prompt
    assert _markers(data) == []
    delivered = sorted(p.name for p in (data / "drone" / "done" / "delivered").glob("*.json"))
    assert delivered == ["aaa111.json", "bbb222.json"]


def test_bell_sets_aside_an_unreadable_marker(setup):
    from harness.scheduler import Scheduler
    data, _ = setup()
    d = data / "drone" / "done"; d.mkdir(parents=True)
    (d / "broken.json").write_text("{not json")
    calls = []

    class S:
        async def _send_agent_message(self, prompt, channel_id):
            calls.append(prompt)
            return True

    asyncio.run(Scheduler._drone_bell_loop(S(), first_delay=0, interval=0, max_ticks=2))
    assert calls == []
    assert (d / "bad" / "broken.json").exists()
    assert not (d / "broken.json").exists()


def test_bell_is_quiet_when_the_drone_is_not_configured():
    from harness.scheduler import Scheduler
    ds.configure(None, lambda s: None)
    calls = []

    class S:
        async def _send_agent_message(self, prompt, channel_id):
            calls.append(prompt)
            return True

    asyncio.run(Scheduler._drone_bell_loop(S(), first_delay=0, interval=0, max_ticks=2))
    assert calls == []


# ── 5.4 status ─────────────────────────────────────────────────────────────

def test_state_counts_running_and_waiting(setup, tmp_path, monkeypatch):
    data, _ = setup()
    ds.qualify(trial=False)
    _write_marker(data, "old1")
    gate = threading.Event()
    monkeypatch.setattr(drone_room, "run_job", _blocking_run_job(gate))
    ds.dispatch(_good(_proj(tmp_path), background=True))
    st = ds.state()
    assert st["running"] == 1 and st["waiting"] == 1
    gate.set()
    assert _wait_for(lambda: ds.state()["running"] == 0)
    assert ds.state()["waiting"] == 2


class StatusCtx:
    def __init__(self, st): self.st = st
    def drone_state(self): return self.st
    def current_drone(self): return ("openai", "m1")
    def held_providers(self): return ["openai"]
    def catalogue(self): return []
    def recommend(self, *a, **k): return []
    def drone_status(self): return {"configured": True, "source": "openai", "candidates": []}


def test_status_shows_running_and_waiting():
    st = {"selected": {"source": "openai", "model": "m1"}, "qualified": True,
          "sandbox": {"available": True}, "health": "active", "running": 2, "waiting": 1}
    text = cm.run("drone", "status", StatusCtx(st))["text"]
    assert "Running: 2" in text and "Waiting to report: 1" in text


def test_status_without_counts_is_unchanged():
    st = {"selected": {"source": "openai", "model": "m1"}, "qualified": True,
          "sandbox": {"available": True}, "health": "active"}
    text = cm.run("drone", "status", StatusCtx(st))["text"]
    assert "Running:" not in text and "Waiting to report:" not in text


def test_the_tool_offers_background():
    from harness import tools
    props = tools._DRONE_TOOL_DEFINITION["input_schema"]["properties"]
    assert props["background"]["type"] == "boolean"
    assert "background" not in tools._DRONE_TOOL_DEFINITION["input_schema"]["required"]


def test_a_finished_job_whose_text_fails_still_leaves_an_error_marker(setup, tmp_path, monkeypatch):
    data, _ = setup()
    ds.qualify(trial=False)
    gate = threading.Event(); gate.set()
    monkeypatch.setattr(drone_room, "run_job", _blocking_run_job(gate))

    def broken(result):
        raise ValueError("cannot format")
    monkeypatch.setattr(ds, "_format_result", broken)
    ds.dispatch(_good(_proj(tmp_path), background=True))
    assert _wait_for(lambda: len(_markers(data)) == 1)
    m = json.loads(_markers(data)[0].read_text())
    assert m["verdict"] == "error" and "cannot format" in m["text"]
    assert _wait_for(lambda: ds.state()["running"] == 0)


def test_the_bell_starts_even_before_the_drone_is_configured():
    import inspect
    from harness.scheduler import Scheduler
    src = inspect.getsource(Scheduler.start)
    i = src.index("_drone_bell_loop")
    guard = src[max(0, i - 600):i]
    assert "done_dir" not in guard     # start order must never silence the bell
    assert "AEDELGARD_DRONE_BELL" in guard
