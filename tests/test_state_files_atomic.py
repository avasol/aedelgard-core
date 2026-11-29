"""Small JSON state files are written atomically, and a torn read is never saved back.

The Tower's Flask threads and the agent's event loop share one process, so
these files are read and written from more than one thread. Each is written
via a temp file in the same directory + ``os.replace`` (readers see the old
file or the new one, never half of one), and a state file that exists but
cannot be parsed is not mistaken for "no file yet" and overwritten.
"""

from __future__ import annotations

import json
import os

import pytest

from harness import compass_profile, key_health
from harness.ambient import AmbientState
from harness.prompt_studio import PromptStudioStore
from harness.scheduler import Scheduler


@pytest.fixture
def replace_fails(monkeypatch):
    """The write dies at its last step: the temp file never becomes the target."""
    def _boom(src, dst):
        raise OSError("simulated failure before the write completed")
    monkeypatch.setattr(os, "replace", _boom)


def _assert_intact(path, before):
    assert path.read_text(encoding="utf-8") == before
    json.loads(before)
    assert [p.name for p in path.parent.iterdir()] == [path.name], "temp file left behind"


# ── the helper itself ────────────────────────────────────────────────────────

def test_helper_writes_and_replaces(tmp_path):
    from harness.atomic_write import write_text_atomic
    target = tmp_path / "state.json"
    target.write_text('{"old": true}', encoding="utf-8")
    write_text_atomic(target, '{"new": "värde"}')
    assert json.loads(target.read_text(encoding="utf-8")) == {"new": "värde"}
    assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_helper_failure_midway_keeps_previous_content(tmp_path, monkeypatch):
    from harness import atomic_write
    target = tmp_path / "state.json"
    target.write_text('{"old": true}', encoding="utf-8")
    real_fdopen = os.fdopen

    def _torn_fdopen(fd, *args, **kwargs):
        handle = real_fdopen(fd, *args, **kwargs)
        real_write = handle.write

        class _Torn:
            def __getattr__(self, name):
                return getattr(handle, name)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                handle.close()

            def write(self, text):
                real_write(text[: len(text) // 2])
                raise OSError("disk full")

        return _Torn()

    monkeypatch.setattr(atomic_write.os, "fdopen", _torn_fdopen)
    with pytest.raises(OSError):
        atomic_write.write_text_atomic(target, '{"new": "a much longer payload"}')
    _assert_intact(target, '{"old": true}')


def test_helper_retries_when_a_reader_briefly_holds_the_target(tmp_path, monkeypatch):
    """Windows: os.replace raises PermissionError while another handle has the
    target open. A reader holds it for microseconds, so the write retries."""
    from harness import atomic_write
    target = tmp_path / "state.json"
    target.write_text('{"old": true}', encoding="utf-8")
    real_replace = os.replace
    calls = []

    def _busy_twice(src, dst):
        calls.append(dst)
        if len(calls) <= 2:
            raise PermissionError(13, "Access is denied")
        return real_replace(src, dst)

    monkeypatch.setattr(os, "replace", _busy_twice)
    monkeypatch.setattr(atomic_write.time, "sleep", lambda s: None)
    atomic_write.write_text_atomic(target, '{"new": true}')
    assert len(calls) == 3
    _assert_intact(target, '{"new": true}')


def test_helper_gives_up_when_the_target_stays_locked(tmp_path, monkeypatch):
    from harness import atomic_write
    target = tmp_path / "state.json"
    target.write_text('{"old": true}', encoding="utf-8")
    calls = []

    def _always_busy(src, dst):
        calls.append(dst)
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(os, "replace", _always_busy)
    monkeypatch.setattr(atomic_write.time, "sleep", lambda s: None)
    with pytest.raises(PermissionError):
        atomic_write.write_text_atomic(target, '{"new": true}')
    assert 1 < len(calls) <= 10
    _assert_intact(target, '{"old": true}')


# ── each state file survives a write that fails before completing ────────────

def test_ambient_state_survives_failed_write(tmp_path, replace_fails):
    amb = AmbientState(str(tmp_path))
    path = tmp_path / "ambient_state.json"
    before = json.dumps({"current_thread": None, "history": [{"seed": "kept"}]})
    path.write_text(before, encoding="utf-8")
    amb.seed_thread("a new thought")
    _assert_intact(path, before)


def test_scheduler_state_survives_failed_write(tmp_path, replace_fails):
    sched = Scheduler.__new__(Scheduler)
    sched._state_path = tmp_path / "scheduler_state.json"
    before = json.dumps({"heartbeat_enabled": False, "pending_wake": {"at": "kept"}})
    sched._state_path.write_text(before, encoding="utf-8")
    sched.heartbeat_enabled = True
    sched.heartbeat_interval = 60
    sched.heartbeat_prompt = None
    sched.heartbeat_started_at = None
    sched.pending_wake = None
    sched._save_state()
    _assert_intact(sched._state_path, before)


def test_key_health_survives_failed_write(tmp_path, replace_fails):
    path = tmp_path / "key_health.json"
    before = json.dumps({"openai": {"status": "ok", "checked": "t", "reason": ""}})
    path.write_text(before, encoding="utf-8")
    key_health.record(tmp_path, "gemini", "failed", "rejected")
    _assert_intact(path, before)


def test_prompt_studio_survives_failed_write(tmp_path, replace_fails):
    path = tmp_path / "config" / "prompt_studio.json"
    path.parent.mkdir()
    before = json.dumps({"included": {}})
    path.write_text(before, encoding="utf-8")
    store = PromptStudioStore(tmp_path)
    store._committed = {"project_context": False}
    with pytest.raises(OSError):
        store._save_committed()
    _assert_intact(path, before)


def test_compass_profile_survives_failed_write(tmp_path, replace_fails):
    path = tmp_path / "visions" / "north.json"
    path.parent.mkdir()
    before = json.dumps({"bearing": "kept"})
    path.write_text(before, encoding="utf-8")
    with pytest.raises(OSError):
        compass_profile.save(tmp_path, "north", {"bearing": "replaced"})
    _assert_intact(path, before)


# ── an unparseable file is not "no file yet" ─────────────────────────────────

TORN = '{"current_thread": null, "history": [{"seed": "a dream worth kee'


def test_ambient_torn_read_is_not_saved_back(tmp_path):
    amb = AmbientState(str(tmp_path))
    path = tmp_path / "ambient_state.json"
    path.write_text(TORN, encoding="utf-8")
    assert amb.get_thread() is None  # readers still degrade quietly
    amb.seed_thread("a new thought")
    amb.advance_thread("more")
    amb.close_thread("done")
    assert path.read_text(encoding="utf-8") == TORN


def test_ambient_missing_file_still_starts_fresh(tmp_path):
    amb = AmbientState(str(tmp_path))
    amb.seed_thread("a new thought")
    data = json.loads((tmp_path / "ambient_state.json").read_text(encoding="utf-8"))
    assert data["current_thread"]["seed"] == "a new thought"
    assert data["history"] == []
    assert set(data) == {"current_thread", "history"}


def test_key_health_torn_read_is_not_saved_back(tmp_path):
    path = tmp_path / "key_health.json"
    torn = '{"openai": {"status": "ok", "checked": "t", "reason": ""}, "gem'
    path.write_text(torn, encoding="utf-8")
    assert key_health.load(tmp_path) == {}  # readers still degrade quietly
    key_health.record(tmp_path, "gemini", "failed", "rejected")
    key_health.clear(tmp_path, "openai")
    assert path.read_text(encoding="utf-8") == torn


def test_key_health_missing_file_still_starts_fresh(tmp_path):
    key_health.record(tmp_path, "gemini", "ok")
    assert key_health.status(tmp_path, "gemini") == "ok"
