"""Wave 4 F9 acceptance tests: ext_runtime closes failed channels and serializes concurrent reloads."""
from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from unittest.mock import patch

from harness import ext_runtime


def test_start_channels_closes_channel_when_start_raises(tmp_path: Path):
    rt = ext_runtime.Runtime(data_root=tmp_path)
    rt.channel_specs = {
        "broken-chan": {
            "cmd": ["echo", "hi"],
            "env": {},
            "cwd": str(tmp_path),
            "inbox": tmp_path / "inbox",
        }
    }

    closed = []

    class FakeChannel:
        def __init__(self, *args, **kwargs):
            pass

        async def start(self):
            raise RuntimeError("handshake failed after spawn")

        async def close(self):
            closed.append("closed")

    class FakeOwners:
        def default_place(self):
            return None

    class FakeAgent:
        mind_name = "test"
        last_media = {}

        async def respond(self, *a, **kw):
            return ""

    with patch.object(ext_runtime, "ProcessChannel", FakeChannel), \
         patch("harness.channel_owners.Owners", return_value=FakeOwners()):
        asyncio.run(rt.start_channels(hub=None, agent=FakeAgent()))

    assert closed == ["closed"], "failed channel must be closed to avoid leaking subprocess/token"
    assert "broken-chan" not in rt._channels
    assert "broken-chan" in rt.errors


def test_reload_is_serialized_and_closes_all_replaced_runtimes(tmp_path: Path):
    created: list[object] = []
    closed: list[object] = []
    active_loads = 0
    max_concurrent_loads = 0
    counter_lock = threading.Lock()

    class FakeRuntime:
        def __init__(self, idx: int):
            self.idx = idx

        def close(self):
            closed.append(self.idx)

    def slow_load(data_root, body=None, **kw):
        nonlocal active_loads, max_concurrent_loads
        with counter_lock:
            active_loads += 1
            max_concurrent_loads = max(max_concurrent_loads, active_loads)
            idx = len(created) + 1
            rt = FakeRuntime(idx)
            created.append(rt)
        time.sleep(0.05)
        with counter_lock:
            active_loads -= 1
        return rt

    prev_current = ext_runtime._current
    prev_attached = ext_runtime._attached
    try:
        ext_runtime._current = None
        ext_runtime._attached = None
        with patch.object(ext_runtime.Runtime, "load", side_effect=slow_load):
            t1 = threading.Thread(target=ext_runtime.reload, args=(tmp_path,))
            t2 = threading.Thread(target=ext_runtime.reload, args=(tmp_path,))
            t1.start()
            t2.start()
            t1.join()
            t2.join()

        assert max_concurrent_loads == 1, f"reload() ran concurrently ({max_concurrent_loads} simultaneous loads)"
        assert len(created) == 2
        # Exactly the non-current runtime must have been closed (zero orphaned runtimes)
        assert len(closed) == 1
        assert ext_runtime._current.idx not in closed
    finally:
        ext_runtime._current = prev_current
        ext_runtime._attached = prev_attached
