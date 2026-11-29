"""v0.8.0 THE OPEN MIND — push-based cascade visibility.

Under test: (1) the progress emitter never breaks the mind, works with sync
and async callbacks, and is a no-op when absent; (2) the Tower SSE surface
guards its edges (unknown turn, empty message, no live loop -> honest
fallback signal); (3) a full simulated turn streams events in order and
terminates the stream on `done`.
"""

import asyncio
import json
import queue
from unittest.mock import MagicMock

from harness.agent import _emit_progress


# ── the emitter ──────────────────────────────────────────────────────

def test_emit_noop_without_callback():
    asyncio.run(_emit_progress(None, type="text", text="x"))  # must not raise


def test_emit_sync_callback():
    seen = []
    asyncio.run(_emit_progress(seen.append, type="tool_start", name="run_shell"))
    assert seen == [{"type": "tool_start", "name": "run_shell"}]


def test_emit_async_callback():
    seen = []
    async def cb(ev):
        seen.append(ev)
    asyncio.run(_emit_progress(cb, type="done"))
    assert seen == [{"type": "done"}]


def test_emit_swallows_callback_errors():
    def bad(ev):
        raise RuntimeError("presentation must not break the mind")
    asyncio.run(_emit_progress(bad, type="text", text="x"))  # must not raise


# ── the Tower SSE surface ────────────────────────────────────────────

def _tower(agent=None, scheduler=None):
    from tower.app import create_tower
    return create_tower(agent=agent or MagicMock(conversations={}),
                        scheduler=scheduler)


def test_events_unknown_turn_404():
    client = _tower().test_client()
    r = client.get("/api/chat/events?turn=nope")
    assert r.status_code == 404


def test_send_empty_message_400():
    client = _tower().test_client()
    r = client.post("/api/chat/send", json={"message": "  "})
    assert r.status_code == 400


def test_send_without_loop_signals_fallback():
    client = _tower(scheduler=None).test_client()
    r = client.post("/api/chat/send", json={"message": "hello"})
    assert r.status_code == 503
    assert r.get_json().get("fallback") is True


def test_full_turn_streams_in_order():
    """Simulate a live loop + an agent whose respond() emits a cascade."""
    loop = asyncio.new_event_loop()
    import threading
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()

    agent = MagicMock(conversations={})
    agent.last_usage = {"input": 1, "output": 2}

    async def fake_respond(message, channel_id="tower", progress=None, turn_id=None):
        await _emit_progress(progress, type="text", text="thinking aloud")
        await _emit_progress(progress, type="tool_start", name="palace_search", input="{}")
        await _emit_progress(progress, type="tool_done", name="palace_search", result="found it")
        return "the answer"
    agent.respond = fake_respond

    scheduler = MagicMock()
    scheduler._loop = loop

    client = _tower(agent=agent, scheduler=scheduler).test_client()
    r = client.post("/api/chat/send", json={"message": "hello"})
    assert r.status_code == 200
    turn = r.get_json()["turn_id"]

    resp = client.get(f"/api/chat/events?turn={turn}")
    events = [json.loads(line[6:]) for line in
              resp.get_data(as_text=True).splitlines()
              if line.startswith("data: ")]
    types = [e["type"] for e in events]
    assert types == ["text", "tool_start", "tool_done", "done"]
    assert events[-1]["text"] == "the answer"
    assert events[-1]["usage"] == {"input": 1, "output": 2}

    loop.call_soon_threadsafe(loop.stop)
    t.join(timeout=5)
