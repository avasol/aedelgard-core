"""THE GLEANER (v0.25.7+) — the catch-up mine for machines that sleep.

The wound: the palace's only scheduled mine rode the 21:00 goodnight tick
(5-minute cron grace, no retry, no boot catch-up) — a PC asleep at that
moment lost the day's mine forever, and the conversation itself was only
ever mined at Clear/Compress/trim. These tests guard the cure:

  1. glean_unmined_days sweeps ONLY the daily-log dir (memory/*.md).
     Journal mining was removed in v0.25.7 — raw .jsonl turns are ephemeral
     and bulk-ingesting them was the primary driver of the ~400k drawer bloat
     that caused the "too many SQL variables" SQLite ceiling.
  2. All three trigger points exist: boot (scheduler.start), morning tick,
     and goodnight (which now gleans instead of log-only mining).

NOTE: every test MOCKS mine_batch_dir — the v0.21.8 lesson (a real
fire-and-forget palace task wedged asyncio.run cleanup and silently hung
two agent sessions) applies to any test touching palace archival.
"""

import asyncio
import inspect
import sys
from pathlib import Path
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import palace  # noqa: E402
from harness import scheduler as sched_mod  # noqa: E402


def _run_glean(monkeypatch, tmp_path, with_journal):
    monkeypatch.setenv("PALACE_ARCHIVE_ROOT", str(tmp_path / "archive"))
    mock = AsyncMock(return_value=True)
    monkeypatch.setattr(palace, "mine_batch_dir", mock)
    mem = tmp_path / "memory"
    mem.mkdir()
    (mem / "2026-07-16.md").write_text("- log line")
    if with_journal:
        j = mem / "journal"
        j.mkdir()
        (j / "2026-07-16.jsonl").write_text('{"role":"user","text":"hi"}\n')
    asyncio.run(palace.glean_unmined_days(str(mem)))
    return mock


def test_gleaner_sweeps_logs_only(monkeypatch, tmp_path):
    """v0.25.7: gleaner mines ONLY daily-logs — journal removed to prevent bloat."""
    mock = _run_glean(monkeypatch, tmp_path, with_journal=True)
    assert mock.await_count == 1
    (logs_call,) = mock.await_args_list
    stage = Path(logs_call.args[0])
    assert stage == tmp_path / "archive" / "daily_logs"
    assert sorted(p.name for p in stage.rglob("*") if p.is_file()) == ["2026-07-16.md"]
    assert (stage / "2026-07-16.md").read_text() == "- log line"
    assert logs_call.kwargs.get("agent") == "gleaner"


def test_gleaner_without_journal_sweeps_logs_only(monkeypatch, tmp_path):
    mock = _run_glean(monkeypatch, tmp_path, with_journal=False)
    assert mock.await_count == 1


def test_gleaner_survives_missing_memory_dir(monkeypatch, tmp_path):
    mock = AsyncMock(return_value=True)
    monkeypatch.setattr(palace, "mine_batch_dir", mock)
    asyncio.run(palace.glean_unmined_days(str(tmp_path / "nowhere")))
    assert mock.await_count == 0  # nothing to glean, nothing attempted


def test_goodnight_gleans_not_log_only():
    src = inspect.getsource(sched_mod.Scheduler._goodnight_routine)
    assert "glean_unmined_days" in src
    assert "archive_daily_logs" not in src


def test_morning_gleans():
    src = inspect.getsource(sched_mod.Scheduler._morning_routine)
    assert "glean_unmined_days" in src


def test_boot_gleans():
    src = inspect.getsource(sched_mod.Scheduler.start)
    assert "glean_unmined_days" in src


def test_all_three_doors_are_fire_and_forget():
    # The mine must never block a greeting, a goodnight, or the boot path:
    # every trigger wraps the glean in ensure_future, never awaits it inline.
    for fn in (sched_mod.Scheduler.start, sched_mod.Scheduler._morning_routine,
               sched_mod.Scheduler._goodnight_routine):
        src = inspect.getsource(fn)
        assert "ensure_future(palace.glean_unmined_days" in src
        assert "await palace.glean_unmined_days" not in src
