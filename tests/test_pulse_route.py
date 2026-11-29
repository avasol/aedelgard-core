"""PROTECTED — job pulse-route-1 (docs/SPEC_signal_convoy.md §2).

The Tower serves the pulse: one snapshot and one event stream, each source read
from the endpoint that already serves it, so the pulse can never disagree with
the page it replaces. Needs job pulse-core-1 applied first."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SOURCES = {"activity": "/api/activity", "readiness": "/api/readiness", "tide": "/api/drone/tide",
           "drone": "/api/drone", "shadow": "/api/sync/shadow", "palace": "/api/palace-stats"}
INTERVALS = {"activity": 1.0, "now": 1.0, "tide": 5.0, "drone": 5.0, "event": 15.0,   # "now": the call in hand
             "readiness": 20.0, "shadow": 30.0, "palace": 120.0}


@pytest.fixture
def tower():
    from tower.app import create_tower
    root = Path(tempfile.mkdtemp(prefix="ae-pulse-"))
    (root / "config").mkdir()
    (root / "memory").mkdir()
    agent = MagicMock()
    agent.memory.config_dir, agent.memory.memory_dir = str(root / "config"), str(root / "memory")
    agent._running_turns = set()
    app = create_tower(agent=agent, scheduler=None)
    return app, app.test_client()


def _without_clock(name, value):
    if name == "tide" and isinstance(value, dict):
        return {k: v for k, v in value.items() if k != "now"}
    return value


def test_the_app_holds_one_pulse_with_each_source_at_its_own_pace(tower):
    from harness.pulse import Pulse
    app, _ = tower
    assert isinstance(app.pulse, Pulse)
    assert app.pulse.intervals == INTERVALS


def test_the_snapshot_is_what_each_endpoint_itself_says(tower):
    _, client = tower
    snap = client.get("/api/pulse").get_json()
    assert set(INTERVALS) <= set(snap)
    errors = set(snap.get("_errors") or [])
    for name, path in SOURCES.items():
        direct = client.get(path)
        if direct.status_code == 200 and direct.is_json:
            assert name not in errors, name
            assert _without_clock(name, snap[name]) == _without_clock(name, direct.get_json()), name
        else:
            assert name in errors, name            # an endpoint that fails is named, never guessed
    events = (client.get("/api/mission/events").get_json() or {}).get("events") or []
    dated = [e for e in events if e.get("ts")]
    newest = max(dated, key=lambda e: e["ts"]) if dated else None
    assert snap["event"] == newest


def test_the_stream_opens_with_the_whole_snapshot(tower):
    _, client = tower
    resp = client.get("/api/pulse/events", buffered=False)
    assert resp.status_code == 200 and resp.mimetype == "text/event-stream"
    assert resp.headers.get("Cache-Control") == "no-cache"
    first = next(iter(resp.response))
    first = first.decode("utf-8") if isinstance(first, bytes) else first
    resp.close()
    assert first.startswith("data: {") and first.endswith("\n\n")
    assert set(INTERVALS) <= set(json.loads(first[len("data: "):]))


def test_the_pulse_only_reads(tower):
    _, client = tower
    assert client.post("/api/pulse").status_code == 405
    assert client.post("/api/pulse/events").status_code == 405
