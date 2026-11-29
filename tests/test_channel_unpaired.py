"""A connected channel with nobody paired must be LOUD on the owner's side.
Planner-written, protected.

Field report 2026-10-12 (a mind moved into a body): Discord connected, no owner
was bound, and every message from the owner was dropped as a stranger's with no
trace anywhere he would look. Strangers still get no reply (SPEC_channels §6);
the noise goes to the body's log and to /status instead.
"""
import asyncio
import logging

from harness.channel_owners import InboundRouter, Owners, unpaired_lines


class Ch:
    def __init__(self, up=True):
        self.up = up

    def connected(self):
        return self.up


class Rec:
    def __init__(self):
        self.calls, self.sent = [], []

    async def respond(self, content, channel_id):
        self.calls.append(content)
        return "r"

    async def send(self, conv, text):
        self.sent.append(text)


def run(c):
    return asyncio.new_event_loop().run_until_complete(c)


def test_connected_and_unpaired_is_named_with_its_count(tmp_path):
    o = Owners(tmp_path)
    o.note_stranger("aedelgard-discord", "1")
    o.note_stranger("aedelgard-discord", "1")
    lines = unpaired_lines(o, {"aedelgard-discord": Ch()})
    assert len(lines) == 1
    assert "aedelgard-discord" in lines[0]
    assert "nobody is paired" in lines[0]
    assert "2" in lines[0]
    assert "/coms" in lines[0]


def test_paired_or_disconnected_channels_are_quiet(tmp_path):
    o = Owners(tmp_path)
    o.bind("tg", "42")
    assert unpaired_lines(o, {"tg": Ch(), "dc": Ch(up=False)}) == []


def test_a_broken_channel_object_never_breaks_status(tmp_path):
    class Bad:
        def connected(self):
            raise RuntimeError("boom")
    assert unpaired_lines(Owners(tmp_path), {"x": Bad(), "y": None}) == []


def test_dropped_message_with_no_owner_warns_once_in_the_log(tmp_path, caplog):
    o = Owners(tmp_path / "a")
    rec = Rec()
    r = InboundRouter("dc-warn", o, respond=rec.respond, send=rec.send)
    with caplog.at_level(logging.WARNING):
        run(r.on_message({"conv": "c", "sender": "9", "text": "hello?"}))
        run(r.on_message({"conv": "c", "sender": "9", "text": "anyone?"}))
    hits = [m for m in caplog.messages if "nobody is paired" in m]
    assert len(hits) == 1
    assert "dc-warn" in hits[0]
    assert rec.calls == [] and rec.sent == []          # stranger rule unchanged


def test_strangers_on_a_paired_channel_do_not_warn(tmp_path, caplog):
    o = Owners(tmp_path / "b")
    o.bind("dc-paired", "42")
    rec = Rec()
    r = InboundRouter("dc-paired", o, respond=rec.respond, send=rec.send)
    with caplog.at_level(logging.WARNING):
        run(r.on_message({"conv": "c", "sender": "9", "text": "hi"}))
    assert not [m for m in caplog.messages if "nobody is paired" in m]
