"""Whose move, on Discord — acceptance tests (docs/SPEC_whose_move_discord.md).

W1: the bot's own status line says whose move it is (body broadcasts, extension applies).
W3: each Discord reply ends with a whose-move chip (last line since 2026-10-25).
One truth: harness.assignments.next_action(); labels identical to the Tower hover.
"""
from __future__ import annotations

import asyncio
import importlib.util
import inspect
from pathlib import Path

import pytest

from harness import whose_move
from harness.channel_owners import InboundRouter, Owners
from harness.channels import ChannelHub
from harness.response_status import Reply, present

ROOT = Path(__file__).resolve().parents[1]
CHAT = ROOT / "tower" / "templates" / "chat.html"
SERVER = ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py"

YOURS = "Your move \u2014 a result is waiting for you"
MINE = "My move \u2014 I'm working on it"
NONE = "Nothing waiting"
UNKNOWN = "Unknown \u2014 couldn't read the job state"

STATUS = {"heading": "aedelgard", "model": "claude-opus-5-5",
          "model_source": "response", "context_tokens": 1234,
          "context_window": 200000, "measurement": "measured"}


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# ── label / chip ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("na,key,emoji,text", [
    ({"state": "waiting_user"}, "yours", "🟠", YOURS),
    ({"state": "working"}, "mine", "🔵", MINE),
    ({"state": "ready"}, "none", "⚪", NONE),
    ({"state": "completed"}, "none", "⚪", NONE),
    ({"state": "interrupted"}, "unknown", "⚫", UNKNOWN),
    ({}, "unknown", "⚫", UNKNOWN),
    (None, "unknown", "⚫", UNKNOWN),
    ("garbage", "unknown", "⚫", UNKNOWN),
    ({"state": 7}, "unknown", "⚫", UNKNOWN),
])
def test_label_maps_next_action(na, key, emoji, text):
    assert whose_move.label(na) == {"key": key, "emoji": emoji, "text": text}


def test_labels_are_the_tower_hover_labels():
    src = CHAT.read_text(encoding="utf-8").replace("\\u2014", "\u2014")
    for text in (YOURS, MINE, NONE, UNKNOWN):
        assert text in src, text


def test_chip_format():
    assert whose_move.chip(get=lambda: {"state": "working"}) == "🔵 **" + MINE + "**"


def test_chip_when_get_raises_is_unknown():
    def boom():
        raise RuntimeError("x")
    assert whose_move.chip(get=boom) == "⚫ **" + UNKNOWN + "**"


def test_chip_default_reads_assignments_at_call_time(monkeypatch):
    from harness import assignments
    monkeypatch.setattr(assignments, "next_action", lambda: {"state": "waiting_user"})
    assert whose_move.chip() == "🟠 **" + YOURS + "**"


# ── present(move=) ──────────────────────────────────────────────────────────

def test_present_appends_move_as_last_line():
    # WHOSE MOVE, EVERYWHERE (2026-10-25): the chip moved from the strip to the end.
    out = present(Reply("hello there", dict(STATUS)), move="🔵 **" + MINE + "**")
    first, rest = out.split("\n\n", 1)
    assert "Ctx" in first and MINE not in first
    assert rest == "hello there\n\n🔵 **" + MINE + "**"


def test_present_without_move_is_unchanged():
    r = Reply("hello there", dict(STATUS))
    assert present(r, move=None) == present(r)


def test_present_unknown_status_still_ends_with_move():
    assert present("boot banner", move="🔵 **x**") == "boot banner\n\n🔵 **x**"


# ── InboundRouter ────────────────────────────────────────────────────────────

class Rec:
    def __init__(self, reply):
        self.reply = reply
        self.sent = []

    async def respond(self, content, channel_id):
        return self.reply

    async def send(self, conv, text, attachments=None):
        self.sent.append(text)


def _route(tmp_path, whose=None, **kw):
    rec = Rec(Reply("hello there", dict(STATUS)))
    o = Owners(tmp_path)
    o.bind("tg", "42")
    if whose is not None:
        kw["whose_move"] = whose
    r = InboundRouter("tg", o, respond=rec.respond, send=rec.send, **kw)
    run(r.on_message({"conv": "c", "sender": "42", "text": "hi"}))
    return rec.sent[-1]


def test_router_puts_chip_on_strip(tmp_path):
    out = _route(tmp_path, whose=lambda: "🟠 **" + YOURS + "**")
    assert out.endswith("\n\n🟠 **" + YOURS + "**")
    assert "hello there" in out


def test_router_without_whose_move_has_no_chip(tmp_path):
    out = _route(tmp_path)
    for text in (YOURS, MINE, NONE, UNKNOWN):
        assert text not in out


def test_router_whose_move_failure_never_blocks_reply(tmp_path):
    def boom():
        raise RuntimeError("x")
    out = _route(tmp_path, whose=boom)
    assert "hello there" in out
    assert UNKNOWN not in out


def test_process_channel_forwards_whose_move(tmp_path):
    from harness.channel_host import ProcessChannel

    def fn():
        return "x"

    async def respond(content, channel_id):
        return "r"
    ch = ProcessChannel("x", ["true"], {}, str(tmp_path), Owners(tmp_path),
                        respond, whose_move=fn)
    assert ch._router.whose_move is fn


def test_runtime_wires_the_real_chip():
    from harness.ext_runtime import Runtime
    src = inspect.getsource(Runtime.start_channels)
    assert "whose_move" in src and "chip" in src


def test_scheduler_starts_presence_loop_with_opt_out():
    src = (ROOT / "harness" / "scheduler.py").read_text(encoding="utf-8")
    assert "presence_loop" in src
    assert "AEDELGARD_WHOSE_MOVE_PRESENCE" in src


# ── ChannelHub.broadcast / signature ────────────────────────────────────────

class FakeCh:
    def __init__(self, name, connected=True, restarts=0, fail=False, notify=True):
        self.name = name
        self._c = connected
        self._r = restarts
        self.fail = fail
        self.got = []
        if not notify:
            self.notify = None

    def connected(self):
        return self._c

    def restarts(self):
        return self._r

    async def notify(self, method, params):
        if self.fail:
            raise RuntimeError("down")
        self.got.append((method, params))


def test_broadcast_reaches_connected_notifiers_only():
    hub = ChannelHub()
    a, b, c, d = (FakeCh("a"), FakeCh("b", connected=False),
                  FakeCh("c", fail=True), FakeCh("d"))
    for ch in (a, b, c, d):
        hub.register(ch)
    names = run(hub.broadcast("presence", {"state": "mine", "text": MINE}))
    assert names == ["a", "d"]
    assert a.got == [("presence", {"state": "mine", "text": MINE})]
    assert b.got == [] and d.got == a.got


def test_broadcast_skips_channel_without_notify():
    hub = ChannelHub()
    e = FakeCh("e", notify=False)
    hub.register(e)
    assert run(hub.broadcast("presence", {})) == []


def test_signature_tracks_connected_restarts():
    hub = ChannelHub()
    hub.register(FakeCh("b", restarts=2))
    hub.register(FakeCh("a"))
    hub.register(FakeCh("z", connected=False))
    assert hub.signature() == (("a", 0), ("b", 2))


# ── presence_loop ───────────────────────────────────────────────────────────

class FakeHub:
    def __init__(self):
        self.sent = []
        self.sig = (("discord", 0),)

    async def broadcast(self, method, params):
        if not self.sig:
            return []
        self.sent.append((method, dict(params)))
        return [n for n, _ in self.sig]

    def signature(self):
        return self.sig


def _loop(hub, states, before_tick=None):
    seq = list(states)

    def get():
        s = seq.pop(0) if seq else states[-1]
        if isinstance(s, Exception):
            raise s
        return {"state": s}

    ticks = {"n": 0}

    async def sleep(_):
        ticks["n"] += 1
        if before_tick:
            before_tick(ticks["n"], hub)

    run(whose_move.presence_loop(hub, get=get, interval=0,
                                 max_ticks=len(states), sleep=sleep))


def test_presence_sent_on_change_only():
    hub = FakeHub()
    _loop(hub, ["working", "working", "waiting_user", "waiting_user"])
    assert hub.sent == [
        ("presence", {"state": "mine", "text": MINE}),
        ("presence", {"state": "yours", "text": YOURS}),
    ]


def test_presence_resent_when_a_channel_restarts():
    hub = FakeHub()

    def bump(n, h):
        if n == 1:
            h.sig = (("discord", 1),)
    _loop(hub, ["ready", "ready"], before_tick=bump)
    assert [p["state"] for _, p in hub.sent] == ["none", "none"]


def test_presence_waits_for_a_connection():
    hub = FakeHub()
    hub.sig = ()

    def connect(n, h):
        if n == 1:
            h.sig = (("discord", 0),)
    _loop(hub, ["working", "working"], before_tick=connect)
    assert hub.sent == [("presence", {"state": "mine", "text": MINE})]


def test_presence_loop_survives_errors():
    hub = FakeHub()
    _loop(hub, [RuntimeError("x"), "working"])
    assert [p["state"] for _, p in hub.sent] == ["unknown", "mine"]


# ── the Discord extension ───────────────────────────────────────────────────

@pytest.fixture(scope="module")
def m():
    pytest.importorskip("discord")
    spec = importlib.util.spec_from_file_location("aedelgard_discord_presence", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("state,status", [
    ("mine", "online"), ("none", "online"), ("yours", "idle"), ("unknown", "idle"),
])
def test_presence_for_maps_dot(m, state, status):
    assert m.presence_for({"state": state, "text": "t"}) == (status, "t")


@pytest.mark.parametrize("params", [
    {"state": "bogus", "text": "t"}, {"state": "mine", "text": ""},
    {"state": "mine", "text": 5}, {"state": "mine"}, {}, None,
])
def test_presence_for_rejects_bad_params(m, params):
    assert m.presence_for(params) is None


def test_presence_for_cuts_to_128(m):
    assert len(m.presence_for({"state": "mine", "text": "x" * 300})[1]) == 128


def test_gate_sends_first_and_dedupes(m):
    g = m.PresenceGate(min_interval=12.0)
    v = ("online", "a")
    assert g.offer(v, now=100.0) == v
    assert g.last == v
    assert g.offer(v, now=200.0) is None


def test_gate_throttles_and_latest_wins(m):
    g = m.PresenceGate(min_interval=12.0)
    g.offer(("online", "a"), now=100.0)
    assert g.offer(("idle", "b"), now=101.0) is None
    assert g.offer(("idle", "c"), now=102.0) is None
    assert g.due(now=105.0) is None
    assert g.due(now=112.0) == ("idle", "c")
    assert g.last == ("idle", "c")
    assert g.due(now=130.0) is None


def test_gate_pending_cleared_when_back_to_last(m):
    g = m.PresenceGate(min_interval=12.0)
    g.offer(("online", "a"), now=100.0)
    g.offer(("idle", "b"), now=101.0)
    assert g.offer(("online", "a"), now=102.0) is None
    assert g.due(now=200.0) is None


def test_gate_after_interval_sends_immediately(m):
    g = m.PresenceGate(min_interval=12.0)
    g.offer(("online", "a"), now=100.0)
    assert g.offer(("idle", "b"), now=113.0) == ("idle", "b")


def test_extension_registers_presence_and_reapplies_on_reconnect(m):
    src = SERVER.read_text(encoding="utf-8")
    assert '@srv.on("presence")' in src
    assert "change_presence" in src and "CustomActivity" in src
    ready = src.split("async def on_ready", 1)[1].split("@client.event", 1)[0]
    resumed = src.split("async def on_resumed", 1)[1].split("@client.event", 1)[0]
    assert "presence" in ready and "presence" in resumed
