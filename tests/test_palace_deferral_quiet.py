"""Palace deferrals (2026-12-22): a lock deferral is the designed path and
stays out of Recent problems (WARNING+); an entry whose sweep retry failed
(OVERDUE) or that is quarantined stays visible. The sweeper re-files a single
deferred drawer through the warm fast draw instead of a cold worker mine."""
import asyncio
import logging
from pathlib import Path

from harness import palace, palace_mine_guard as g


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _levels(caplog, needle):
    return [r.levelno for r in caplog.records if needle in r.getMessage()]


def test_lock_deferral_logs_info_not_warning(tmp_path, caplog):
    bd = tmp_path / "agent_add_x"; bd.mkdir()
    diag = g.MineDiagnosis(kind="lock", holder_pid=1)
    with caplog.at_level(logging.INFO):
        g.defer_drawer_batch(bd, diag, archive_root=tmp_path, wing="w")
    assert _levels(caplog, "mine deferred") == [logging.INFO]


def test_failed_retry_is_overdue_warning_then_quarantine_error(tmp_path, caplog):
    bd = tmp_path / "agent_add_y"; bd.mkdir()
    diag = g.MineDiagnosis(kind="lock", holder_pid=1)
    with caplog.at_level(logging.INFO):
        for _ in range(g.QUEUE_MAX_FAILURES):
            g.enqueue_failure(tmp_path, bd, diag, agent="agent-add", wing="w", mode=None, extract=None)
    assert _levels(caplog, "unmined OVERDUE") == [logging.WARNING] * (g.QUEUE_MAX_FAILURES - 2)
    assert _levels(caplog, "unmined QUARANTINE") == [logging.ERROR]


def _deferred_batch(tmp_path: Path, room: str | None = None) -> tuple[Path, Path]:
    bd = tmp_path / "agent_add_2026-12-22T21-05-31_compass"
    target = bd / room if room else bd
    target.mkdir(parents=True)
    f = target / "2026-12-22T21-05-31_compass.md"
    f.write_text("# Agent-filed drawer\n\n- filed: x\n- wing: w\n- origin: correction\n"
                 "- confidence: 0.7\n- session: s1\n- mind_version: 1.30.12-mind\n\n---\n\nbody\n",
                 encoding="utf-8")
    return bd, f


def test_sweep_refiles_single_drawer_warm(tmp_path, monkeypatch):
    bd, f = _deferred_batch(tmp_path, room="decisions")
    calls = []
    monkeypatch.setattr(palace, "_try_fast_draw",
                        lambda p, wing, room, content, src, **kw: calls.append((wing, room, src, kw)) or True)

    async def no_mine(*a, **k):
        raise AssertionError("a single drawer must not be re-mined cold")
    monkeypatch.setattr(palace, "mine_batch_dir", no_mine)
    monkeypatch.setattr(palace, "_stamp_corridor_for_batch", lambda *a, **k: 0)

    async def no_refresh(*a, **k):
        return None
    monkeypatch.setattr(palace, "refresh_wake_up_cache", no_refresh)

    assert run(palace._remine_queued(bd, "agent-add", "w", None, None)) is True
    wing, room, src, kw = calls[0]
    assert (wing, room, src) == ("w", "decisions", str(f))
    assert kw == {"origin": "correction", "confidence": 0.7,
                  "session_id": "s1", "mind_version": "1.30.12-mind"}


def test_sweep_falls_back_to_mine_when_warm_refile_fails(tmp_path, monkeypatch):
    bd, _ = _deferred_batch(tmp_path)

    def boom(*a, **k):
        raise RuntimeError("palace is held by PID 9 (x)")
    monkeypatch.setattr(palace, "_try_fast_draw", boom)
    mined = []

    async def mine(batch_dir, **k):
        mined.append(batch_dir)
        return True
    monkeypatch.setattr(palace, "mine_batch_dir", mine)

    assert run(palace._remine_queued(bd, "agent-add", "w", None, None)) is True
    assert mined == [bd]


def test_sweep_keeps_mining_conversation_batches(tmp_path, monkeypatch):
    bd = tmp_path / "conversation_x"; bd.mkdir()
    monkeypatch.setattr(palace, "_try_fast_draw",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no fast draw")))
    mined = []

    async def mine(batch_dir, **k):
        mined.append(k)
        return True
    monkeypatch.setattr(palace, "mine_batch_dir", mine)

    assert run(palace._remine_queued(bd, "convo-capture", "w", "convos", "exchange")) is True
    assert mined[0]["mode"] == "convos"


def test_sweep_drop_of_vanished_batch_is_a_warning(tmp_path, caplog):
    gone = tmp_path / "agent_add_gone"  # never created: deleted before filing
    g.enqueue_failure(tmp_path, gone, g.MineDiagnosis(kind="lock"), agent="agent-add",
                      wing="w", mode=None, extract=None)

    async def mine(*a):
        raise AssertionError("a vanished batch is never mined")

    with caplog.at_level(logging.INFO):
        s = run(g.sweep_unmined(tmp_path, mine))
    assert s["dropped"] == 1 and g.load_queue(tmp_path) == []
    assert _levels(caplog, "unmined DROPPED: agent_add_gone") == [logging.WARNING]
