"""Wave 1 (A2 & A3) acceptance tests: verified supersede_drawer and bounded daily_logs staging."""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

from harness import palace, palace_mine_guard as mine_guard


class _FakeCollection:
    def __init__(self, ids):
        self._ids = set(ids)

    def get(self, ids=None, include=None):
        found = [i for i in (ids or []) if i in self._ids]
        return {"ids": found, "documents": ["old doc" for _ in found]}


def test_supersede_drawer_does_not_mark_old_when_add_drawer_fails(monkeypatch):
    marked = []
    kg_calls = []

    monkeypatch.setattr(palace, "_drawers_collection", lambda: _FakeCollection(["old_drawer_1"]))
    monkeypatch.setattr(
        palace, "_set_drawer_status",
        lambda did, status, extra=None: marked.append((did, status, extra)) or True,
    )
    monkeypatch.setattr(palace, "kg_invalidate", lambda *args: kg_calls.append(args))

    async def _fail_add(**kwargs):
        return "[palace add] refused: binary payload detected — a payload is not a memory."

    monkeypatch.setattr(palace, "add_drawer", _fail_add)

    out = asyncio.run(
        palace.supersede_drawer(
            old_query="old fact",
            new_content="replacement",
            drawer_id="old_drawer_1",
            invalidate_kg=("subj", "pred", "obj"),
        )
    )

    assert marked == [], f"Old drawer must not be marked superseded when add_drawer fails; got {marked}"
    assert kg_calls == [], f"KG triple must not be invalidated when add_drawer fails; got {kg_calls}"
    assert "not superseded" in out.lower() or "left active" in out.lower() or "unchanged" in out.lower()


def test_supersede_drawer_does_not_mark_old_when_add_drawer_deferred(monkeypatch):
    marked = []

    monkeypatch.setattr(palace, "_drawers_collection", lambda: _FakeCollection(["old_drawer_2"]))
    monkeypatch.setattr(
        palace, "_set_drawer_status",
        lambda did, status, extra=None: marked.append((did, status)) or True,
    )

    async def _deferred_add(**kwargs):
        return "[palace add] mine deferred — lock held. Content is safe and queued for retry."

    monkeypatch.setattr(palace, "add_drawer", _deferred_add)

    out = asyncio.run(
        palace.supersede_drawer(
            old_query="old fact",
            new_content="replacement",
            drawer_id="old_drawer_2",
        )
    )

    assert marked == [], f"Old drawer must remain active while replacement is deferred; got {marked}"
    assert "mine deferred" in out.lower()


def test_supersede_drawer_marks_old_when_add_drawer_succeeds(monkeypatch):
    marked = []

    monkeypatch.setattr(palace, "_drawers_collection", lambda: _FakeCollection(["old_drawer_3"]))
    monkeypatch.setattr(
        palace, "_set_drawer_status",
        lambda did, status, extra=None: marked.append((did, status)) or True,
    )

    async def _ok_add(**kwargs):
        return "Filed to palace: wing=`agent`, path=fix.md — verified searchable now."

    monkeypatch.setattr(palace, "add_drawer", _ok_add)

    out = asyncio.run(
        palace.supersede_drawer(
            old_query="old fact",
            new_content="replacement",
            drawer_id="old_drawer_3",
        )
    )

    assert len(marked) == 1
    assert marked[0] == ("old_drawer_3", "superseded")
    assert "superseded old drawer" in out.lower()


def test_stage_daily_logs_prunes_stale_staged_files_below_max_batch_files(tmp_path):
    memory_dir = tmp_path / "memory"
    stage_dir = tmp_path / "archive" / "daily_logs"
    memory_dir.mkdir(parents=True)
    stage_dir.mkdir(parents=True)

    now = time.time()
    old_mtime = now - 60 * 86400

    # Pre-populate stage_dir with 320 stale daily logs (> MAX_BATCH_FILES = 300)
    for i in range(320):
        year = 2025 + (i // 365)
        day_num = (i % 365) + 1
        month = min(12, (day_num - 1) // 28 + 1)
        day = ((day_num - 1) % 28) + 1
        fname = f"{year:04d}-{month:02d}-{day:02d}.md"
        # Ensure unique filenames across all 320 entries
        p = stage_dir / f"{2020 + (i // 100):04d}-{(i % 12) + 1:02d}-{(i % 28) + 1:02d}.md"
        if p.exists():
            # Use valid YYYY-MM-DD pattern guaranteed unique
            y = 2000 + (i // 300)
            m = ((i // 25) % 12) + 1
            d = (i % 25) + 1
            p = stage_dir / f"{y:04d}-{m:02d}-{d:02d}.md"
        p.write_text(f"old log {i}\n", encoding="utf-8")
        os.utime(p, (old_mtime, old_mtime))

    # One fresh daily log in memory_dir
    fresh = memory_dir / "2026-11-22.md"
    fresh.write_text("- fresh entry today\n", encoding="utf-8")

    staged_names: list[str] = []
    result = palace.stage_daily_logs(memory_dir, stage_dir=stage_dir, recent_days=7, staged_out=staged_names)

    assert result == stage_dir
    assert "2026-11-22.md" in staged_names
    # Stale files must be pruned so preflight never refuses with kind="oversize"
    remaining = list(stage_dir.glob("*.md"))
    assert len(remaining) <= mine_guard.MAX_BATCH_FILES
    assert (stage_dir / "2026-11-22.md").is_file()
    assert mine_guard.preflight(stage_dir) is None
    # Original memory_dir must be untouched
    assert fresh.is_file()
