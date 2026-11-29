"""ONE TURN, ONE ID — the Edge asks liveness about the id IT handed the mind.

Field, 2026-11-07 (the operator: "my edge widget no longer seems to work" — two
"Connection closed before a reply arrived" in a row, and the reply never landed).

The wound: `TurnTracker.begin()` returns an INTEGER protocol counter (1, 2, 3 …),
which is what the Edge stream reports to the widget and what the widget's
turn/ack loop keys on. `Agent.respond` is meanwhile called with a
`uuid.uuid4().hex` STRING, and `Agent.turn_liveness` reads machine truth from
`_running_turns` — a set of those STRINGS. Since 105cde1 (I-027) the Edge passed
the INT to the liveness question. `1 in {"3b0a…"}` is False, so the verdict was
"ended", the generator emitted `stream_ended` and BROKE — closing a live stream
in ~0 ms while the turn ran on for minutes. Two id spaces for one turn, and the
verdict crossed between them (scar S001's class: a value's SHAPE at the
destination, not its shape at the source).

Measured on the pre-cut tree: the stream lasted 0.01 s against a turn that
needed 6 s, having emitted turn / status / stream_ended and no `done`.

These tests are red-first on that tree: the first two fail (false early end, and
the two ids disagreeing) while the third passes before and after — the INTEGER
protocol id must NOT change, because the widget's poll/ack loop and the
`/api/edge/turn/<int:turn_id>/ack` route are Edge Protocol v1.1.
"""
import asyncio
import json
import threading
import time
from unittest.mock import MagicMock

import pytest

from harness import edge as edge_core, ui_approval
from harness.channels import ChannelHub

TOK = "k" * 43
H = {"X-Edge-Token": TOK}

# The liveness check fires at the first quiet tick of the generator loop
# (q.get(timeout=2)). The stub turn must therefore outlive that tick by a wide
# margin, or the race — not the logic — decides the test.
TURN_SECONDS = 3.0


def _sse(resp):
    return [json.loads(l[6:]) for l in resp.get_data(as_text=True).splitlines()
            if l.startswith("data: ")]


@pytest.fixture()
def loop():
    lp = asyncio.new_event_loop()
    t = threading.Thread(target=lp.run_forever, daemon=True)
    t.start()
    yield lp
    lp.call_soon_threadsafe(lp.stop)


@pytest.fixture()
def wired(tmp_path, monkeypatch, loop):
    """A Tower whose agent behaves like the real one about turn identity:

    * `respond` registers the turn_id it was GIVEN in a running set (exactly
      what harness/agent.py does at `self._running_turns.add(turn_id)`);
    * `turn_liveness` answers from that same set, membership-tested verbatim —
      so an id of the wrong SHAPE reports `running: False`, as in production.
    """
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setattr(ui_approval, "_closed", {})

    agent = MagicMock(conversations={})
    agent.channels = ChannelHub()
    agent.last_usage = {}
    agent.last_media = {}
    agent.journal.read_day = lambda day: []
    agent._running_turns = set()
    agent.seen = {"respond": None, "liveness": []}

    async def respond(content, channel_id=None, progress=None, turn_id=None, **kw):
        agent.seen["respond"] = turn_id
        agent._running_turns.add(turn_id)
        try:
            if progress:
                progress({"type": "text", "text": "thinking"})
            await asyncio.sleep(TURN_SECONDS)
            return "the real answer"
        finally:
            agent._running_turns.discard(turn_id)

    def turn_liveness(turn_id, quiet_s=None, tool_in_progress=False):
        agent.seen["liveness"].append(turn_id)
        running = turn_id in agent._running_turns
        return {"running": running, "verdict": "live" if running else "ended",
                "tool_in_progress": bool(tool_in_progress)}

    agent.respond = respond
    agent.turn_liveness = turn_liveness

    from tower.app import create_tower
    sched = MagicMock()
    sched._loop = loop
    app = create_tower(agent=agent, scheduler=sched)
    app.edge.saver = lambda t: None
    app.edge.set_token(TOK)
    app.edge.media_dirs = []
    app.edge.trace_dir = str(tmp_path / "edge-trace")
    return app, agent


def test_a_live_turn_is_not_ended_early(wired):
    """The stream must carry the whole turn. Pre-cut: stream_ended at ~0.01s."""
    app, _ = wired
    t0 = time.time()
    evs = _sse(app.test_client().post(
        "/api/edge/stream", headers=H, json={"message": "hello"}))
    elapsed = time.time() - t0

    assert not any(e.get("t") == "stream_ended" for e in evs), (
        "a live turn was declared ended: " + json.dumps(evs))
    assert evs[-1].get("t") == "done" and evs[-1].get("v") == "the real answer", (
        "the reply must arrive on the stream: " + json.dumps(evs))
    assert elapsed >= TURN_SECONDS - 1.0, (
        "the stream closed after %.2fs against a %.1fs turn" % (elapsed, TURN_SECONDS))


def test_the_liveness_question_uses_the_id_the_mind_was_given(wired):
    """One turn, one id. Asked about an id the mind never saw, the verdict is a
    guess — and the guess was 'ended'."""
    app, agent = wired
    _sse(app.test_client().post("/api/edge/stream", headers=H, json={"message": "hi"}))

    assert agent.seen["respond"], "the agent never ran"
    assert agent.seen["liveness"], "the stream never asked for liveness"
    assert set(agent.seen["liveness"]) == {agent.seen["respond"]}, (
        "liveness was asked about %r but the mind was given %r"
        % (agent.seen["liveness"][:3], agent.seen["respond"]))


def test_the_integer_protocol_id_is_unchanged(wired):
    """Edge Protocol v1.1: the widget's turn/ack loop speaks INTEGERS. The fix
    must not migrate that wire id to the mind's uuid."""
    app, _ = wired
    c = app.test_client()
    evs = _sse(c.post("/api/edge/stream", headers=H, json={"message": "hello"}))
    turn = evs[0]["v"]
    assert isinstance(turn, int) and not isinstance(turn, bool), (
        "the protocol turn id must stay an integer, got %r" % (turn,))
    p = c.get("/api/edge/poll", headers=H).get_json()
    assert turn in p["edge_turns"]["done"], "the tracker must still book the turn"
    assert c.post("/api/edge/turn/%d/ack" % turn, headers=H).status_code == 200
