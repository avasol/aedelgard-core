"""THE DRONE WATCHDOG (2026-10-23): a silently-lost job still rings the bell.

Slice 5's bell rings when a background job leaves a marker in drone/done/
(docs/SPEC_drone.md §5.3). But a job can vanish WITHOUT a marker: the body
cycles while it runs (the daily EventBridge restart, or a keeper-triggered
cycle), or its worker thread dies before the marker is written. drone_service's
`_running` map is IN-MEMORY ONLY, so after a restart nothing knows a job was
ever in flight — the mind waits for a bell that can never ring.

Field evidence (2026-10-23): the body cycled at 11:02:58 with a conversation
mid-turn; a background drone job in flight across such a cycle would have been
lost with no notice.

The fix: a durable RUNNING LEDGER under drone/running/<id>.json, written when a
background job starts and cleared when its verdict exists. A sweep — run by the
bell loop each tick (drone_service.sweep_lost_jobs) — turns any ledger entry
with NO live thread and NO verdict into a synthesized 'lost' marker, so the bell
rings with a specific notice instead of the mind waiting forever.

Out of scope (named, not silently dropped): a job whose thread is ALIVE but
HUNG. Killing a Python thread is impossible; that needs process isolation, a
separate design.
"""
import asyncio
import json
import sys
import threading
import time

import pytest

from harness import drone_room
from harness import drone_service as ds
from tests.test_drone_service import _proj, setup  # noqa: F401  (fixture re-used)


def _good(proj, **extra):
    return {"path": str(proj), "task": "Make add add.",
            "test_cmd": [sys.executable, "check_calc.py"],
            "protected": ["check_calc.py"], **extra}


def _wait_for(pred, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def _running_dir(data):
    return data / "drone" / "running"


def _running_ids(data):
    d = _running_dir(data)
    return sorted(p.stem for p in d.glob("*.json")) if d.exists() else []


def _done_ids(data):
    d = data / "drone" / "done"
    return sorted(p.stem for p in d.glob("*.json")) if d.exists() else []


def _blocking_run_job(gate, result=None, exc=None):
    def fake(job, *a, **k):
        gate.wait(10)
        if exc is not None:
            raise exc
        return dict(result or {"verdict": "pass", "stop_reason": "finished",
                               "steps": 1, "usd": 0.0}, id=job["id"])
    return fake


# ── the ledger: written on start, cleared when a verdict exists ─────────────
def test_background_job_leaves_a_running_ledger_then_clears_it(setup, tmp_path, monkeypatch):
    data, _ = setup()
    ds.qualify(trial=False)
    gate = threading.Event()
    monkeypatch.setattr(drone_room, "run_job", _blocking_run_job(gate))
    out = ds.dispatch(_good(_proj(tmp_path), background=True))
    jid = out.split("Drone job ")[1].split(" ")[0]
    # While it runs, the ledger names it — durable, not just the in-memory map:
    assert _wait_for(lambda: _running_ids(data) == [jid])
    assert _done_ids(data) == []
    gate.set()
    assert _wait_for(lambda: _done_ids(data) == [jid])
    # On a normal finish the ledger is cleared:
    assert _wait_for(lambda: _running_ids(data) == [])


# ── the sweep: a lost job (no live thread, no verdict) becomes a marker ─────
def test_sweep_turns_a_lost_job_into_a_marker(setup, tmp_path):
    data, _ = setup()
    rd = _running_dir(data)
    rd.mkdir(parents=True)
    (rd / "deadbeef00.json").write_text(json.dumps(
        {"id": "deadbeef00", "model": "m1", "task": "the lost one",
         "started_at": "2026-10-23T09:00:00+00:00"}), encoding="utf-8")
    swept = ds.sweep_lost_jobs()
    assert swept == ["deadbeef00"]
    # A verdict now exists and the ledger entry is gone — the bell can ring:
    m = json.loads((data / "drone" / "done" / "deadbeef00.json").read_text())
    assert m["verdict"] == "lost"
    assert "deadbeef00" in m["text"] and "no verdict" in m["text"].lower()
    assert _running_ids(data) == []


def test_sweep_ignores_a_job_whose_thread_is_alive(setup, tmp_path, monkeypatch):
    data, _ = setup()
    ds.qualify(trial=False)
    gate = threading.Event()
    monkeypatch.setattr(drone_room, "run_job", _blocking_run_job(gate))
    ds.dispatch(_good(_proj(tmp_path), background=True))
    assert _wait_for(lambda: _running_ids(data))   # ledger present
    assert ds.sweep_lost_jobs() == []               # but it is genuinely alive
    assert _done_ids(data) == []
    gate.set()
    assert _wait_for(lambda: _done_ids(data))


def test_sweep_drops_a_stale_ledger_when_a_verdict_already_exists(setup, tmp_path):
    data, _ = setup()
    rd = _running_dir(data)
    rd.mkdir(parents=True)
    (rd / "abc123.json").write_text(json.dumps({"id": "abc123", "model": "m1"}),
                                    encoding="utf-8")
    dd = data / "drone" / "done"
    dd.mkdir(parents=True, exist_ok=True)
    (dd / "abc123.json").write_text(json.dumps({"id": "abc123", "verdict": "pass"}),
                                    encoding="utf-8")
    assert ds.sweep_lost_jobs() == []          # nothing LOST — the verdict exists
    assert _running_ids(data) == []            # the stale ledger entry is dropped
    assert json.loads((dd / "abc123.json").read_text())["verdict"] == "pass"  # untouched


def test_sweep_is_a_noop_when_unconfigured():
    ds.configure(None, lambda s: None)
    assert ds.sweep_lost_jobs() == []


def test_sweep_never_raises_on_an_unreadable_ledger(setup, tmp_path):
    data, _ = setup()
    rd = _running_dir(data)
    rd.mkdir(parents=True)
    (rd / "garbage.json").write_text("{not json", encoding="utf-8")
    # An unreadable ledger must not crash the tick; it is set aside, not retried.
    ds.sweep_lost_jobs()
    assert "garbage" not in _running_ids(data)


# ── the bell rings for a lost job through the SAME one-call path ────────────
def test_bell_sweeps_and_rings_for_a_lost_job(setup):
    """The sweep runs INSIDE the bell loop: a running-ledger entry with no live
    thread and no verdict becomes a 'lost' marker, delivered like any other."""
    from harness.scheduler import Scheduler
    data, _ = setup()
    rd = data / "drone" / "running"
    rd.mkdir(parents=True)
    (rd / "deadbeef00.json").write_text(json.dumps(
        {"id": "deadbeef00", "model": "m1", "task": "lost"}), encoding="utf-8")
    calls = []

    class S:
        async def _send_agent_message(self, prompt, channel_id):
            calls.append((prompt, channel_id))
            return True

    asyncio.run(Scheduler._drone_bell_loop(S(), first_delay=0, interval=0, max_ticks=2))
    assert len(calls) == 1
    prompt, channel = calls[0]
    assert channel == "drone"
    assert prompt.startswith("[SYSTEM:DRONE_DONE]")
    assert "deadbeef00" in prompt
    assert "no verdict" in prompt.lower()
    # Delivered and off the ledger:
    delivered = sorted(p.name for p in (data / "drone" / "done" / "delivered").glob("*.json"))
    assert delivered == ["deadbeef00.json"]
    assert _running_ids(data) == []
