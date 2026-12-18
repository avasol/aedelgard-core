"""Timers that survive a restart, and model calls that reach the cost ledger.

1. A daily routine (morning / goodnight / extension) that already fired today
   does NOT fire again when the body restarts inside its 5-minute grace.
2. A heartbeat loop resumes what is left of its persisted fire time instead of
   starting the whole interval over; an overdue beat waits RESUME_GRACE_SECONDS.
3. Job notices waiting in the queue survive a restart and are spoken once.
4. Side model calls (/compress, the /supreme planner, Discord compact) write a
   cost-ledger row with their own channel.
"""
from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import cost_ledger  # noqa: E402
from harness import heartbeat_schedule as hb  # noqa: E402
from harness import job_queue  # noqa: E402
from harness import scheduler as sched_mod  # noqa: E402


def _sched(tmp_path: Path) -> sched_mod.Scheduler:
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "memory").mkdir(exist_ok=True)
    return sched_mod.Scheduler(agent=MagicMock(), config_dir=str(tmp_path / "config"),
                               memory_dir=str(tmp_path / "memory"))


def _run_cron_once(sched, monkeypatch, now):
    class _FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now if tz is not None else now.replace(tzinfo=None)

    async def _stop(_secs):
        raise asyncio.CancelledError()

    fired = []

    async def cb():
        fired.append(True)

    monkeypatch.setattr(sched_mod, "datetime", _FakeDateTime)
    monkeypatch.setattr(sched_mod.asyncio, "sleep", _stop)
    asyncio.run(sched._cron_loop("goodnight", time(21, 0), cb, workday_only=False))
    return fired


# ── 1. daily routines ─────────────────────────────────────────────────────

def test_restart_inside_grace_does_not_fire_goodnight_twice(tmp_path, monkeypatch):
    now = datetime(2026, 12, 17, 21, 2, 0, tzinfo=sched_mod.CET)
    assert _run_cron_once(_sched(tmp_path), monkeypatch, now) == [True]
    state = json.loads((tmp_path / "config" / "scheduler_state.json").read_text())
    assert state["cron_fired"]["goodnight"] == "2026-12-17"

    # A fresh process (restart) one minute later, still inside the grace.
    later = datetime(2026, 12, 17, 21, 3, 0, tzinfo=sched_mod.CET)
    restarted = _sched(tmp_path)
    assert _run_cron_once(restarted, monkeypatch, later) == []


def test_a_new_day_still_fires_after_yesterdays_persisted_fire(tmp_path, monkeypatch):
    now = datetime(2026, 12, 17, 21, 1, 0, tzinfo=sched_mod.CET)
    assert _run_cron_once(_sched(tmp_path), monkeypatch, now) == [True]
    tomorrow = datetime(2026, 12, 18, 21, 1, 0, tzinfo=sched_mod.CET)
    assert _run_cron_once(_sched(tmp_path), monkeypatch, tomorrow) == [True]


# ── 2. heartbeat resume ───────────────────────────────────────────────────

def test_resume_uses_what_is_left_of_the_persisted_fire_time():
    s = SimpleNamespace(heartbeat_next_fire_at=1000.0 + 240)
    assert hb.resume_sleep_seconds(s, 600, now=1000.0) == 240


def test_resume_overdue_beat_waits_the_grace_not_a_full_interval():
    s = SimpleNamespace(heartbeat_next_fire_at=500.0)
    assert hb.resume_sleep_seconds(s, 600, now=1000.0) == hb.RESUME_GRACE_SECONDS


def test_resume_fresh_arm_and_missing_time_keep_the_pause():
    assert hb.resume_sleep_seconds(SimpleNamespace(heartbeat_next_fire_at=1599.9), 600, now=1000.0) == 600
    assert hb.resume_sleep_seconds(SimpleNamespace(heartbeat_next_fire_at=None), 600, now=1000.0) == 600
    # A saved time further away than the pause (clock moved) never stretches it.
    assert hb.resume_sleep_seconds(SimpleNamespace(heartbeat_next_fire_at=9000.0), 600, now=1000.0) == 600


def test_restarted_heartbeat_loop_sleeps_the_remainder(tmp_path, monkeypatch):
    s = _sched(tmp_path)
    s.heartbeat_enabled = True
    s.heartbeat_interval = 10
    s.heartbeat_next_fire_at = hb._time.time() + 120   # 2 of 10 minutes left
    slept = []

    async def fake_sleep(secs):
        slept.append(secs)
        raise asyncio.CancelledError()

    asyncio.run(hb.run_heartbeat_loop(s, sleep_fn=fake_sleep))
    assert slept and 110 <= slept[0] <= 120


# ── 3. job queue ──────────────────────────────────────────────────────────

def test_waiting_job_notices_survive_a_restart_and_are_spoken_once(tmp_path):
    first = _sched(tmp_path)
    job_queue.enqueue_job(first, "build finished", job="b1", wait_idle=False)  # no loop yet
    assert (tmp_path / "config" / job_queue.QUEUE_FILE_NAME).exists()

    second = _sched(tmp_path)                                   # the restart
    spoken = []

    async def send(prompt, channel_id):
        spoken.append((prompt, channel_id))
        return True

    second._send_agent_message = send

    async def go():
        second._loop = asyncio.get_running_loop()
        job_queue.boot(second)
        await second._job_task

    asyncio.run(go())
    assert spoken == [("build finished", "job")]
    assert not (tmp_path / "config" / job_queue.QUEUE_FILE_NAME).exists()


# ── 4. side model calls in the cost ledger ────────────────────────────────

def _resp(text="ok"):
    usage = SimpleNamespace(input_tokens=11, cache_read_input_tokens=2,
                            cache_creation_input_tokens=3, output_tokens=5)
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], usage=usage)


def _rows(memory_dir):
    path = Path(memory_dir) / "cost_ledger.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_record_response_writes_a_row_with_its_channel(tmp_path):
    cost_ledger.record_response(tmp_path, "m1", "p1", _resp(), "compress")
    (row,) = _rows(tmp_path)
    assert row["channel"] == "compress" and row["model"] == "m1"
    assert (row["input"], row["cache_read"], row["cache_write"], row["output"]) == (11, 2, 3, 5)


def test_record_response_never_raises_on_junk(tmp_path):
    cost_ledger.record_response(tmp_path, "m", "p", object(), "graft")
    assert not (tmp_path / "cost_ledger.jsonl").exists()


def test_planner_call_is_ledgered(tmp_path, monkeypatch):
    from harness import agent as agent_mod
    from harness import providers

    class _P:
        name = "openai"

        async def complete(self, **kw):
            return _resp("plan")

    monkeypatch.setattr(providers, "make_provider", lambda *a, **k: _P())
    plan, _model = asyncio.run(agent_mod.call_planner(
        "do it", "", provider="openai", model="gpt-x", memory_dir=tmp_path))
    assert plan == "plan"
    (row,) = _rows(tmp_path)
    assert row["channel"] == "supreme" and row["provider"] == "openai"


def test_discord_compact_summary_call_is_ledgered(tmp_path, monkeypatch):
    from harness import compaction

    class _P:
        name = "anthropic"
        default_model = "claude-x"

        async def complete(self, **kw):
            return _resp("short")

    monkeypatch.setattr(compaction, "get_economy_summary_model", lambda _p: "cheap-model")
    big = {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "t1", "content": "x" * 4000}]}
    msgs = [big] + [{"role": "assistant", "content": "a"}] * 30
    out = asyncio.run(compaction.compact_conversation(msgs, _P(), memory_dir=tmp_path))
    assert out["summaries_created"] == 1
    (row,) = _rows(tmp_path)
    assert row["channel"] == "compact" and row["model"] == "cheap-model"
