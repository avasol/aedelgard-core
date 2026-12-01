"""Acceptance tests for Scheduler.enqueue_job, Tower-only JobWatcher boot,
and provider empty-reply placeholder suppression on silent ticks.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from harness.channels import ChannelHub
from harness.providers import _EMPTY_REPLY_PLACEHOLDER
from harness.scheduler import Scheduler


class _RecordingJournal:
    def __init__(self):
        self.rows = []

    def append(self, role, content, *, channel="", meta=None):
        self.rows.append({"role": role, "content": content, "channel": channel, "meta": meta or {}})


def _make_scheduler(tmp_path, agent):
    journal = _RecordingJournal()
    agent.journal = journal
    hub = ChannelHub(journal_getter=lambda: journal)
    sched = Scheduler(
        agent=agent,
        config_dir=str(tmp_path / "config"),
        memory_dir=str(tmp_path / "memory"),
        hub=hub,
    )
    return sched, journal


def test_enqueue_job_rejects_empty_prompt(tmp_path):
    agent = SimpleNamespace(_running_turns=set(), _running_channels={}, model="test-model")
    sched, _ = _make_scheduler(tmp_path, agent)
    with pytest.raises(ValueError):
        sched.enqueue_job("")
    with pytest.raises(ValueError):
        sched.enqueue_job("   \n\t  ")


def test_enqueue_job_fifo_serialized_verbatim_with_job_event_tower_only(tmp_path):
    """Multiple job notices queue FIFO, run one at a time, pass caller prompt
    verbatim, emit event='job' (no restart/eager preamble), and succeed Tower-only.
    """
    seen_prompts = []
    active = 0
    max_concurrent = 0

    class _Agent:
        model = "test-model"
        _running_turns = set()
        _running_channels = {}

        async def respond(self, prompt, channel_id="", progress=None, origin="user"):
            nonlocal active, max_concurrent
            active += 1
            max_concurrent = max(max_concurrent, active)
            seen_prompts.append((prompt, channel_id, origin))
            await asyncio.sleep(0.02)
            active -= 1
            return f"ack:{prompt}"

    async def _run():
        agent = _Agent()
        sched, journal = _make_scheduler(tmp_path, agent)
        sched._loop = asyncio.get_running_loop()

        r1 = sched.enqueue_job("Build #101 green", job="build-101", wait_idle=False)
        r2 = sched.enqueue_job("Build #102 green", job="build-102", wait_idle=False)
        assert r1["queued"] is True
        assert r2["queued"] is True
        assert r2["depth"] >= 1

        assert sched._job_task is not None
        await asyncio.wait_for(sched._job_task, timeout=5.0)

        assert max_concurrent == 1
        assert seen_prompts == [
            ("Build #101 green", "job", "system"),
            ("Build #102 green", "job", "system"),
        ]
        # Tower-only delivery wrote two job-labeled entries, zero eager/restart lines
        assert len(journal.rows) == 2
        for row, expected in zip(journal.rows, ("ack:Build #101 green", "ack:Build #102 green")):
            assert row["channel"] == "tower"
            assert row["meta"].get("event") == "job"
            assert "Job" in row["content"]
            assert expected in row["content"]
            low = row["content"].lower()
            assert "cycled" not in low
            assert "cycle is clean" not in low
            assert "mae govannen" not in low

    asyncio.run(_run())


def test_enqueue_job_waits_for_foreground_turn_but_not_background(tmp_path):
    """wait_idle=True queues behind an in-flight foreground holder turn,
    and does NOT block on Steward/Dreamer background turns.
    """
    events = []

    class _Agent:
        model = "test-model"

        def __init__(self):
            self._running_turns = {"fg-1"}
            self._running_channels = {"fg-1": "tower"}

        async def respond(self, prompt, channel_id="", progress=None, origin="user"):
            events.append(("job_start", set(self._running_turns)))
            return f"done:{prompt}"

    async def _run():
        agent = _Agent()
        sched, _ = _make_scheduler(tmp_path, agent)
        sched._loop = asyncio.get_running_loop()

        sched.enqueue_job("Release artifact ready", wait_idle=True)

        # While foreground turn is active, job must not start
        await asyncio.sleep(0.08)
        assert events == []

        # Swap foreground turn for a background steward turn: job may now run
        agent._running_turns = {"bg-1"}
        agent._running_channels = {"bg-1": "steward"}

        await asyncio.wait_for(sched._job_task, timeout=3.0)
        assert len(events) == 1
        assert events[0][0] == "job_start"
        assert "fg-1" not in events[0][1]

    asyncio.run(_run())


def test_scheduler_start_starts_job_watcher_without_discord(tmp_path):
    """On a Tower-only body (no Discord), Scheduler.start() starts agent.job_watcher."""
    started = []

    class _Watcher:
        def start(self):
            started.append(True)

    agent = SimpleNamespace(
        _running_turns=set(),
        _running_channels={},
        model="test-model",
        job_watcher=_Watcher(),
    )

    async def _run():
        sched, _ = _make_scheduler(tmp_path, agent)
        sched.start()
        try:
            assert started == [True]
        finally:
            sched.stop()

    asyncio.run(_run())


def test_empty_reply_placeholder_suppressed_as_silent_tick(tmp_path):
    """Provider empty-reply placeholder must be suppressed like an empty string
    on silent scheduler ticks (never delivered to Tower/Discord).
    """
    class _Agent:
        model = "gemini-test"
        _running_turns = set()
        _running_channels = {}

        async def respond(self, prompt, channel_id="", progress=None, origin="user"):
            return _EMPTY_REPLY_PLACEHOLDER

    async def _run():
        agent = _Agent()
        sched, journal = _make_scheduler(tmp_path, agent)
        ok = await sched._send_agent_message("check status", channel_id="heartbeat")
        assert ok is True
        assert journal.rows == []

    asyncio.run(_run())
