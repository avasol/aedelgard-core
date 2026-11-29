"""THE LAST WORD — acceptance tests (written before the change).

When the body is stopped by a signal (systemd stop, Ctrl-C, a server-mode
kill), the mind used to die mid-thought with no record, and a kill during a
palace write could truncate the vector index. Now, on SIGTERM/SIGINT:
  - if a one-shot wake is armed (a deliberate restart), nothing extra is
    written: the wake already carries the context;
  - otherwise one daily-log line records the moment of death;
  - in every case the palace collection is closed cleanly.
The body never auto-arms a wake from a dying process (unlike a server that
must recover unattended, a body is usually closed by its own user).
"""
import signal
from datetime import datetime
from pathlib import Path

import pytest

from harness import last_word

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 10, 6, 14, 5, 9)


class _Mem:
    def __init__(self):
        self.lines = []

    def append_daily_log(self, entry):
        self.lines.append(entry)


class _Agent:
    def __init__(self):
        self.memory = _Mem()


class _Sched:
    def __init__(self, wake=None):
        self.pending_wake = wake
        self.saved = 0

    def _save_state(self):
        self.saved += 1


def test_compose_names_signal_and_time():
    s = last_word.compose_last_word("SIGTERM", NOW)
    assert "LAST WORD (SIGTERM)" in s
    assert "14:05:09" in s
    assert "memory/journal/2026-10-06.jsonl" in s


def test_unarmed_death_writes_one_line_and_closes(monkeypatch):
    closed = []
    monkeypatch.setattr(last_word, "_close_chroma", lambda: closed.append(1))
    agent, sched = _Agent(), _Sched()
    assert last_word.on_termination("SIGTERM", agent, sched, NOW) is True
    assert len(agent.memory.lines) == 1 and "LAST WORD (SIGTERM)" in agent.memory.lines[0]
    assert closed == [1]
    assert sched.pending_wake is None and sched.saved == 0  # never auto-arms


def test_armed_restart_writes_nothing_but_still_closes(monkeypatch):
    closed = []
    monkeypatch.setattr(last_word, "_close_chroma", lambda: closed.append(1))
    agent, sched = _Agent(), _Sched(wake="[SYSTEM:WAKE:X] carry on")
    assert last_word.on_termination("SIGINT", agent, sched, NOW) is False
    assert agent.memory.lines == []
    assert closed == [1]


def test_persist_failure_never_blocks_death(monkeypatch):
    closed = []
    monkeypatch.setattr(last_word, "_close_chroma", lambda: closed.append(1))

    class _Boom:
        def append_daily_log(self, entry):
            raise OSError("disk full")

    agent = _Agent()
    agent.memory = _Boom()
    last_word.on_termination("SIGTERM", agent, _Sched(), NOW)  # must not raise
    assert closed == [1]


def test_close_chroma_never_raises(monkeypatch):
    import harness.palace as palace

    def _boom():
        raise RuntimeError("no palace")
    monkeypatch.setattr(palace, "_drawers_collection", _boom)
    last_word._close_chroma()


def test_message_is_generic():
    s = last_word.compose_last_word("SIGTERM", NOW)
    for word in ("covenant", "EventBridge", "Discord"):
        assert word not in s


@pytest.mark.skipif(not hasattr(signal, "SIGTERM"), reason="posix signals")
def test_install_registers_both_handlers():
    old_int, old_term = signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)
    try:
        last_word.install(_Agent(), _Sched())
        assert signal.getsignal(signal.SIGINT) not in (old_int, signal.SIG_DFL)
        assert signal.getsignal(signal.SIGTERM) not in (old_term, signal.SIG_DFL)
    finally:
        signal.signal(signal.SIGINT, old_int)
        signal.signal(signal.SIGTERM, old_term)


def test_main_installs_the_last_word():
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "last_word" in src and "install(" in src


def test_second_signal_still_dies(monkeypatch):
    # Review finding 2026-10-06: the double-fire guard must stop a second
    # PERSIST, never swallow a second Ctrl-C.
    calls = []
    monkeypatch.setattr(last_word, "on_termination", lambda *a: calls.append(1))
    old = signal.getsignal(signal.SIGINT)
    try:
        last_word.install(_Agent(), _Sched())
        h = signal.getsignal(signal.SIGINT)
        for _ in range(2):
            with pytest.raises(KeyboardInterrupt):
                h(signal.SIGINT, None)
        assert calls == [1]
    finally:
        signal.signal(signal.SIGINT, old)
