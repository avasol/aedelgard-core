"""Acceptance tests for modernized, neutral, configurable JobWatcher."""
from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path

from harness.channels import ChannelHub
from harness.job_watcher import JobWatcher
from harness.providers import _EMPTY_REPLY_PLACEHOLDER


class _RecordingJournal:
    def __init__(self):
        self.rows = []

    def append(self, role, content, *, channel="", meta=None):
        self.rows.append({"role": role, "content": content, "channel": channel, "meta": meta or {}})


def test_marker_dir_default_env_and_explicit(tmp_path, monkeypatch):
    monkeypatch.delenv("AEDELGARD_JOB_MARKER_DIR", raising=False)
    agent = type("A", (), {"journal": None})()

    w_default = JobWatcher(agent=agent)
    assert w_default.marker_dir == Path(tempfile.gettempdir()) / "aedelgard-jobs"
    assert "galadriel" not in str(w_default.marker_dir).lower()

    env_dir = tmp_path / "env-jobs"
    monkeypatch.setenv("AEDELGARD_JOB_MARKER_DIR", str(env_dir))
    w_env = JobWatcher(agent=agent)
    assert w_env.marker_dir == env_dir

    explicit_dir = tmp_path / "explicit-jobs"
    w_explicit = JobWatcher(agent=agent, marker_dir=explicit_dir)
    assert w_explicit.marker_dir == explicit_dir


def test_start_is_idempotent(tmp_path):
    async def _run():
        agent = type("A", (), {"journal": None})()
        w = JobWatcher(agent=agent, marker_dir=tmp_path / "markers")
        w.start()
        first_task = w._task
        assert first_task is not None
        w.start()
        assert w._task is first_task
        first_task.cancel()
        try:
            await first_task
        except asyncio.CancelledError:
            pass

    asyncio.run(_run())


def test_marker_with_caller_prompt_runs_verbatim_and_delivers_job_event(tmp_path):
    seen = []

    class _Agent:
        def __init__(self, journal):
            self.journal = journal
            self._running_turns = set()
            self._running_channels = {}

        async def respond(self, prompt, channel_id="", origin="user"):
            seen.append((prompt, channel_id, origin))
            return "Build #77 is ready for review."

    async def _run():
        journal = _RecordingJournal()
        agent = _Agent(journal)
        hub = ChannelHub(journal_getter=lambda: journal)
        marker_dir = tmp_path / "markers"
        marker_dir.mkdir()
        marker = marker_dir / "build-77.done"
        marker.write_text(
            json.dumps({
                "job": "build-77",
                "status": "SUCCESS",
                "prompt": "Build #77 finished cleanly. Summarize artifacts.",
            }),
            encoding="utf-8",
        )

        w = JobWatcher(agent=agent, hub=hub, marker_dir=marker_dir)
        await w._check_markers()

        assert seen == [("Build #77 finished cleanly. Summarize artifacts.", "job", "system")]
        assert not marker.exists()
        assert marker.with_suffix(".processed").exists()
        assert len(journal.rows) == 1
        row = journal.rows[0]
        assert row["channel"] == "tower"
        assert row["meta"].get("event") == "job"
        assert "Job" in row["content"]
        assert "Build #77 is ready for review." in row["content"]
        assert "cycled" not in row["content"].lower()

    asyncio.run(_run())


def test_marker_without_prompt_uses_neutral_generic_format(tmp_path):
    seen = []

    class _Agent:
        def __init__(self, journal):
            self.journal = journal
            self._running_turns = set()
            self._running_channels = {}

        async def respond(self, prompt, channel_id="", origin="user"):
            seen.append(prompt)
            return "Noted."

    async def _run():
        journal = _RecordingJournal()
        agent = _Agent(journal)
        hub = ChannelHub(journal_getter=lambda: journal)
        marker_dir = tmp_path / "markers"
        marker_dir.mkdir()
        (marker_dir / "sync.done").write_text(
            json.dumps({"job": "nightly-sync", "status": "SUCCESS"}),
            encoding="utf-8",
        )

        w = JobWatcher(agent=agent, hub=hub, marker_dir=marker_dir)
        fallback = w._format_notification({"job": "nightly-sync", "status": "SUCCESS"})
        assert "narration" not in fallback.lower()
        assert "chunks narrated" not in fallback.lower()

        await w._check_markers()
        assert len(seen) == 1
        assert "nightly-sync" in seen[0]
        assert "narration" not in seen[0].lower()

    asyncio.run(_run())


def test_marker_suppresses_empty_reply_placeholder(tmp_path):
    class _Agent:
        def __init__(self, journal):
            self.journal = journal
            self._running_turns = set()
            self._running_channels = {}

        async def respond(self, prompt, channel_id="", origin="user"):
            return _EMPTY_REPLY_PLACEHOLDER

    async def _run():
        journal = _RecordingJournal()
        agent = _Agent(journal)
        hub = ChannelHub(journal_getter=lambda: journal)
        marker_dir = tmp_path / "markers"
        marker_dir.mkdir()
        (marker_dir / "quiet.done").write_text(
            json.dumps({"job": "quiet", "prompt": "Report only if broken."}),
            encoding="utf-8",
        )

        w = JobWatcher(agent=agent, hub=hub, marker_dir=marker_dir)
        await w._check_markers()
        assert journal.rows == []

    asyncio.run(_run())
