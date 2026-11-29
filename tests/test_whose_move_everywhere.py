"""WHOSE MOVE, EVERYWHERE — docs/SPEC_whose_move_everywhere.md."""
import asyncio
import inspect

import pytest

from harness import whose_move
from harness.channels import ChannelHub
from harness.response_status import Reply, present

MINE = "🔵 **My move \u2014 I'm working on it**"
NONE = "⚪ **Nothing waiting**"
YOURS = "🟠 **Your move \u2014 a result is waiting for you**"
STATUS = {"heading": "aedelgard", "model": "m", "model_source": "response",
          "context_tokens": 1, "context_window": 2, "measurement": "measured"}


def run(c):
    return asyncio.new_event_loop().run_until_complete(c)


@pytest.fixture(autouse=True)
def _reset():
    whose_move.set_live_turns(None)
    yield
    whose_move.set_live_turns(None)


def _na(state):
    return lambda: {"state": state}


# ── current() ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("state", ["ready", "completed"])
def test_live_turn_upgrades_idle_to_working(monkeypatch, state):
    monkeypatch.setattr(whose_move.assignments, "next_action", _na(state))
    whose_move.set_live_turns(lambda: {"tower"})
    assert whose_move.current()["state"] == "working"
    assert whose_move.chip() == MINE


@pytest.mark.parametrize("state", ["waiting_user", "working", "bogus"])
def test_other_states_pass_through(monkeypatch, state):
    monkeypatch.setattr(whose_move.assignments, "next_action", _na(state))
    whose_move.set_live_turns(lambda: {"tower"})
    assert whose_move.current()["state"] == state


def test_no_live_turns_stays_idle(monkeypatch):
    monkeypatch.setattr(whose_move.assignments, "next_action", _na("ready"))
    whose_move.set_live_turns(lambda: set())
    assert whose_move.chip() == NONE


def test_raising_live_source_counts_as_none(monkeypatch):
    monkeypatch.setattr(whose_move.assignments, "next_action", _na("ready"))
    def boom():
        raise RuntimeError("x")
    whose_move.set_live_turns(boom)
    assert whose_move.chip() == NONE


def test_unset_source_is_none(monkeypatch):
    monkeypatch.setattr(whose_move.assignments, "next_action", _na("completed"))
    assert whose_move.chip() == NONE


def test_presence_loop_defaults_to_current():
    src = inspect.getsource(whose_move.presence_loop)
    assert "current" in src


def test_scheduler_registers_live_turns_and_hub_chip():
    from harness import scheduler
    src = inspect.getsource(scheduler)
    assert "set_live_turns(" in src and "live_channels" in src
    assert "hub.whose_move" in src


# ── present() ───────────────────────────────────────────────────────────

def test_chip_is_last_line_not_in_strip():
    out = present(Reply("hello there", dict(STATUS)), move=MINE)
    first = out.split("\n\n", 1)[0]
    assert MINE not in first
    assert out.endswith("\n\n" + MINE)
    assert "hello there" in out


def test_unknown_status_with_move_gets_chip_at_end():
    assert present("boot banner", move=MINE) == "boot banner\n\n" + MINE


def test_move_none_unchanged():
    r = Reply("hello there", dict(STATUS))
    assert present(r, move=None) == present(r)
    assert present("plain") == "plain"


# ── hub deliveries ──────────────────────────────────────────────────────

class Chan:
    name = "discord"
    def __init__(self):
        self.sent = []
    def connected(self):
        return True
    async def deliver(self, text):
        self.sent.append(text)
        return True
    async def deliver_to(self, text, conv):
        self.sent.append(text)
        return True


class Journal:
    def __init__(self):
        self.rows = []
    def append(self, *a, **k):
        self.rows.append((a, k))


def _hub():
    j = Journal()
    hub = ChannelHub(journal_getter=lambda: j)
    ch = Chan()
    hub.register(ch)
    return hub, ch, j


@pytest.mark.parametrize("presented", [True, False])
def test_hub_delivery_ends_with_chip(presented, monkeypatch):
    monkeypatch.delenv("AEDELGARD_WHOSE_MOVE_CHIP", raising=False)
    hub, ch, j = _hub()
    hub.whose_move = lambda: YOURS
    run(hub.deliver("Worker job x finished", presented=presented))
    assert ch.sent[-1].endswith("\n\n" + YOURS)
    assert "Worker job x finished" in ch.sent[-1]
    assert YOURS not in repr(j.rows)  # journal copy never carries it


def test_scoped_delivery_ends_with_chip(monkeypatch):
    monkeypatch.delenv("AEDELGARD_WHOSE_MOVE_CHIP", raising=False)
    hub, ch, _ = _hub()
    hub.whose_move = lambda: MINE
    run(hub.deliver_receipt("hi", target="discord", conversation="c1"))
    assert ch.sent[-1].endswith("\n\n" + MINE)


def test_hub_without_whose_move_unchanged():
    hub, ch, _ = _hub()
    assert getattr(hub, "whose_move", None) is None
    run(hub.deliver("plain", presented=False))
    assert ch.sent[-1] == "plain"


def test_hub_chip_failure_still_sends(monkeypatch):
    monkeypatch.delenv("AEDELGARD_WHOSE_MOVE_CHIP", raising=False)
    hub, ch, _ = _hub()
    def boom():
        raise RuntimeError("x")
    hub.whose_move = boom
    run(hub.deliver("plain", presented=False))
    assert ch.sent[-1] == "plain"


@pytest.mark.parametrize("v", ["0", "false", "off", "no"])
def test_hub_chip_opt_out(monkeypatch, v):
    monkeypatch.setenv("AEDELGARD_WHOSE_MOVE_CHIP", v)
    hub, ch, _ = _hub()
    hub.whose_move = lambda: MINE
    run(hub.deliver("plain", presented=False))
    assert ch.sent[-1] == "plain"


# ── router acknowledged path ────────────────────────────────────────────

def test_router_ack_carries_chip(tmp_path):
    from harness.channel_owners import InboundRouter, Owners
    sent = []
    async def respond(content, cid):
        return ""
    async def send(conv, text, attachments=None):
        sent.append(text)
    o = Owners(tmp_path); o.bind("tg", "42")
    r = InboundRouter("tg", o, respond=respond, send=send, whose_move=lambda: NONE)
    run(r.on_message({"conv": "c", "sender": "42", "text": "hi"}))
    assert sent[-1].endswith(NONE)
