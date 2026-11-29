"""Wave 4 F8 + F10 acceptance tests: scheduler reloads ext_runtime on recall and applies shadow push backoff."""
from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import patch

from harness import ext_catalogue, ext_runtime, mind_sync
from harness.scheduler import Scheduler


def test_recall_loop_reloads_ext_runtime_when_extensions_disabled(tmp_path: Path):
    mem_dir = tmp_path / "memory"
    cfg_dir = tmp_path / "config"
    mem_dir.mkdir(parents=True)
    cfg_dir.mkdir(parents=True)

    sched = Scheduler.__new__(Scheduler)
    sched._memory_dir = str(mem_dir)
    sched._state_path = cfg_dir / "scheduler_state.json"

    reloaded: list[Path] = []

    def fake_reload(data_root, **_kw):
        reloaded.append(Path(data_root))

    sleep_calls = 0

    async def fake_sleep(_delay):
        nonlocal sleep_calls
        sleep_calls += 1
        if sleep_calls >= 2:
            raise asyncio.CancelledError()

    with patch.object(asyncio, "sleep", side_effect=fake_sleep), \
         patch.object(ext_catalogue, "refresh_recalls", return_value={"disabled": ["bad-ext"]}), \
         patch.object(ext_runtime, "reload", side_effect=fake_reload):
        try:
            asyncio.run(sched._recall_loop())
        except asyncio.CancelledError:
            pass

    assert reloaded == [tmp_path], f"expected ext_runtime.reload({tmp_path}), got {reloaded}"


def test_shadow_loop_records_backoff_on_push_failure_and_skips_immediate_retry(tmp_path: Path):
    mem_dir = tmp_path / "memory"
    cfg_dir = tmp_path / "config"
    mem_dir.mkdir(parents=True)
    cfg_dir.mkdir(parents=True)

    sched = Scheduler.__new__(Scheduler)
    sched._memory_dir = str(mem_dir)
    sched._state_path = cfg_dir / "scheduler_state.json"

    push_calls = 0

    class FailingClient:
        def push(self, _data_root):
            nonlocal push_calls
            push_calls += 1
            raise RuntimeError("network down")

    sleep_calls = 0
    fake_now = 1_700_000_000.0

    async def fake_sleep(_delay):
        nonlocal sleep_calls, fake_now
        sleep_calls += 1
        fake_now += 60.0
        if sleep_calls >= 3:
            raise asyncio.CancelledError()

    with patch.object(asyncio, "sleep", side_effect=fake_sleep), \
         patch("time.time", side_effect=lambda: fake_now), \
         patch.object(mind_sync, "newest_mutation", return_value=fake_now - 600.0), \
         patch.object(mind_sync, "MindSyncClient", FailingClient):
        try:
            asyncio.run(sched._shadow_loop())
        except asyncio.CancelledError:
            pass

    assert push_calls == 1, f"expected backoff to prevent second push 60s later, got {push_calls} calls"
    state = mind_sync.load_sync_state(tmp_path)
    assert int(state.get("consecutive_failures") or 0) >= 1
    assert float(state.get("next_push_after") or 0.0) > fake_now
