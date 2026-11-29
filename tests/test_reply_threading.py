"""REPLY THREADING (docs/SPEC_reply_threading.md).

The body remembers which inbound message a turn answers and hands that id to
the channel as ``reply_to``; each channel turns it into its own reply feature.
Discord: the first chunk carries a message reference (no author ping). A
refused reference never loses the reply. Messages the mind starts itself
(worker notices, scheduled ticks) carry no reply_to.
"""
from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path

import pytest

from harness.channel_owners import InboundRouter, Owners

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py"


def run(coro):
    return asyncio.run(coro)


# ── the body: InboundRouter ────────────────────────────────────────────────

class KwRecorder:
    def __init__(self):
        self.sent = []

    async def respond(self, content, channel_id):
        return "the reply"

    async def send(self, conv, text, attachments=None, reply_to=None):
        self.sent.append({"conv": conv, "text": text, "reply_to": reply_to})


@pytest.fixture
def owned(tmp_path, monkeypatch):
    monkeypatch.delenv("AEDELGARD_REPLY_THREADING", raising=False)

    def make(send, respond):
        o = Owners(tmp_path)
        o.bind("tg", "42")
        return InboundRouter("tg", o, respond=respond, send=send)
    return make


def test_final_reply_carries_the_inbound_message_id(owned):
    rec = KwRecorder()
    r = owned(rec.send, rec.respond)
    run(r.on_message({"conv": "c", "sender": "42", "text": "hi",
                      "message_id": "1431234567890123456"}))
    assert rec.sent, "no reply sent"
    assert rec.sent[-1]["reply_to"] == "1431234567890123456"


def test_no_message_id_means_no_reply_to(owned):
    rec = KwRecorder()
    r = owned(rec.send, rec.respond)
    run(r.on_message({"conv": "c", "sender": "42", "text": "hi"}))
    assert rec.sent[-1]["reply_to"] is None


@pytest.mark.parametrize("bad", ["", "abc", "12; drop", 123, None, "1" * 40])
def test_malformed_message_id_is_ignored(owned, bad):
    rec = KwRecorder()
    r = owned(rec.send, rec.respond)
    run(r.on_message({"conv": "c", "sender": "42", "text": "hi",
                      "message_id": bad}))
    assert rec.sent[-1]["reply_to"] is None


def test_two_argument_sender_still_gets_the_reply(owned):
    sent = []

    async def send(conv, text):
        sent.append((conv, text))

    async def respond(content, channel_id):
        return "the reply"

    r = owned(send, respond)
    run(r.on_message({"conv": "c", "sender": "42", "text": "hi",
                      "message_id": "999"}))
    assert sent and "the reply" in sent[-1][1]


def test_opt_out_env_drops_reply_to(owned, monkeypatch):
    monkeypatch.setenv("AEDELGARD_REPLY_THREADING", "0")
    rec = KwRecorder()
    r = owned(rec.send, rec.respond)
    run(r.on_message({"conv": "c", "sender": "42", "text": "hi",
                      "message_id": "999"}))
    assert rec.sent[-1]["reply_to"] is None


# ── the body: ProcessChannel._send → deliver params ────────────────────────

def _process_channel():
    from harness.channel_host import ProcessChannel
    ch = object.__new__(ProcessChannel)
    ch.calls = []

    async def request(method, params, timeout=None):
        ch.calls.append((method, dict(params)))
        return {"ok": True}
    ch.request = request
    return ch


def test_send_passes_reply_to_into_deliver():
    ch = _process_channel()
    assert run(ch._send("c", "text", None, reply_to="999")) is True
    assert ch.calls == [("deliver", {"conv": "c", "text": "text", "reply_to": "999"})]


def test_send_without_reply_to_keeps_the_old_params():
    ch = _process_channel()
    run(ch._send("c", "text"))
    assert ch.calls == [("deliver", {"conv": "c", "text": "text"})]


# ── the Discord extension ──────────────────────────────────────────────────

def _load():
    spec = importlib.util.spec_from_file_location("aedelgard_discord_thread", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def m():
    return _load()


class Channel:
    id = 555

    def __init__(self, refuse_reference=False):
        self.sent = []
        self.refuse_reference = refuse_reference

    async def send(self, content=None, **kw):
        if self.refuse_reference and kw.get("reference") is not None:
            raise RuntimeError("Unknown message")
        self.sent.append((content, kw))


class Followup:
    def __init__(self):
        self.sent = []

    async def send(self, content=None, **kw):
        self.sent.append((content, kw))


class Interaction:
    def __init__(self):
        self.followup = Followup()


def _worker(m, channel):
    w = object.__new__(m.DiscordWorker)
    w.pending = m.PendingInteractions()
    w._stop_typing = lambda conv: None

    async def _resolve(conv):
        return channel
    w._resolve_channel = _resolve
    return w


def _ref_id(kw):
    ref = kw.get("reference")
    return None if ref is None else getattr(ref, "message_id", None)


def test_first_chunk_replies_to_the_message_without_pinging(m):
    ch = Channel()
    w = _worker(m, ch)
    run(w._deliver("123", "hello", None, reply_to="999"))
    content, kw = ch.sent[0]
    assert content == "hello"
    assert _ref_id(kw) == 999
    assert kw.get("mention_author") is False
    assert getattr(kw["reference"], "fail_if_not_exists", True) is False


def test_only_the_first_chunk_is_a_reply(m):
    ch = Channel()
    w = _worker(m, ch)
    run(w._deliver("123", "x" * 4500, None, reply_to="999"))
    assert len(ch.sent) >= 2
    assert _ref_id(ch.sent[0][1]) == 999
    assert all(kw.get("reference") is None for _, kw in ch.sent[1:])


def test_no_reply_to_sends_plainly(m):
    ch = Channel()
    w = _worker(m, ch)
    run(w._deliver("123", "plain"))
    assert ch.sent == [("plain", {})]


def test_refused_reference_falls_back_to_a_plain_message(m):
    ch = Channel(refuse_reference=True)
    w = _worker(m, ch)
    run(w._deliver("123", "still arrives", None, reply_to="999"))
    assert [c for c, _ in ch.sent] == ["still arrives"]
    assert ch.sent[0][1].get("reference") is None


def test_slash_followup_is_never_given_a_reference(m):
    ch = Channel()
    w = _worker(m, ch)
    inter = Interaction()
    w.pending.put("123", inter)
    run(w._deliver("123", "slash reply", None, reply_to="999"))
    assert inter.followup.sent[0][0] == "slash reply"
    assert "reference" not in inter.followup.sent[0][1]


def test_malformed_reply_to_is_ignored_by_the_extension(m):
    ch = Channel()
    w = _worker(m, ch)
    run(w._deliver("123", "plain", None, reply_to="not-an-id"))
    assert ch.sent == [("plain", {})]


def test_deliver_passes_reply_to_through(m):
    w = object.__new__(m.DiscordWorker)
    w.connected = True
    seen = {}

    async def _deliver(conv, text, attachments=None, reply_to=None):
        seen.update(conv=conv, text=text, reply_to=reply_to)

    def _submit(coro, timeout=12):
        return asyncio.run(coro)
    w._deliver = _deliver
    w._submit = _submit
    assert w.deliver({"conv": "1", "text": "t", "reply_to": "999"}) == {"ok": True}
    assert seen["reply_to"] == "999"


def test_inbound_message_carries_its_id(m):
    """_on_message notifies the body with message_id = str(message.id)."""
    src = SERVER.read_text(encoding="utf-8")
    body = src.split("async def _on_message", 1)[1].split("\n    def ", 1)[0]
    assert '"message_id": str(message.id)' in body
