"""Acceptance tests for fresh_narrative.shadow_observe stall guards."""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import fresh_narrative as fn  # noqa: E402
from harness import palace  # noqa: E402


def test_shadow_observe_is_opt_in_by_default(tmp_path, monkeypatch):
    """When AEDELGARD_FRESH_NARRATIVE_SHADOW is unset, shadow_observe is a no-op."""
    monkeypatch.delenv("AEDELGARD_FRESH_NARRATIVE_SHADOW", raising=False)
    called = []
    monkeypatch.setattr(palace, "search", lambda *a, **kw: called.append(a) or "hit")

    fn.shadow_observe(tmp_path, "chan1", "hello world", [{"role": "user", "content": "hello"}])
    time.sleep(0.15)
    assert called == []
    assert not (tmp_path / "fresh_narrative_shadow").exists()


def test_shadow_observe_runs_when_explicitly_enabled(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_FRESH_NARRATIVE_SHADOW", "1")
    monkeypatch.setattr(fn, "_is_mine_busy", lambda: False)
    monkeypatch.setattr(palace, "search", lambda q, k=3: f"results for {q[:20]}")

    fn.shadow_observe(tmp_path, "chan1", "check status", [{"role": "user", "content": "check status"}])
    # _SHADOW_LOCK is acquired synchronously before shadow_observe returns and
    # released in _run()'s finally block after _append_jsonl() flushes/closes.
    # Waiting on it eliminates the TOCTOU window where open(path, "a") creates
    # a 0-byte .jsonl file before write()+flush() complete under CPU load.
    assert fn._SHADOW_LOCK.acquire(timeout=6.0), "shadow_observe thread did not finish within 6.0s"
    fn._SHADOW_LOCK.release()

    shadow_dir = tmp_path / "fresh_narrative_shadow"
    files = list(shadow_dir.glob("*.jsonl"))
    assert len(files) == 1
    row = json.loads(files[0].read_text(encoding="utf-8").strip())
    assert row["channel"] == "chan1"
    assert "results for" in row["hits_preview"]


def test_shadow_observe_single_flight_drops_overlapping_calls(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_FRESH_NARRATIVE_SHADOW", "1")
    monkeypatch.setattr(fn, "_is_mine_busy", lambda: False)
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def _slow_search(q, k=3):
        calls.append(q)
        entered.set()
        release.wait(timeout=2.0)
        return "ok"

    monkeypatch.setattr(palace, "search", _slow_search)
    fn.shadow_observe(tmp_path, "chan1", "first query", [{"role": "user", "content": "first"}])
    assert entered.wait(timeout=1.5)

    # Overlapping call while first is still running must be dropped immediately.
    fn.shadow_observe(tmp_path, "chan1", "second query", [{"role": "user", "content": "second"}])
    time.sleep(0.1)
    release.set()
    assert fn._SHADOW_LOCK.acquire(timeout=6.0), "first shadow_observe thread did not release _SHADOW_LOCK"
    fn._SHADOW_LOCK.release()
    assert len(calls) == 1


def test_shadow_observe_skips_while_palace_mine_is_busy(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_FRESH_NARRATIVE_SHADOW", "1")
    monkeypatch.setattr(fn, "_is_mine_busy", lambda: True)
    called = []
    monkeypatch.setattr(palace, "search", lambda *a, **kw: called.append(a) or "hit")

    fn.shadow_observe(tmp_path, "chan1", "busy mine query", [{"role": "user", "content": "busy"}])
    time.sleep(0.15)
    assert called == []
    assert not (tmp_path / "fresh_narrative_shadow").exists()
