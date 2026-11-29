"""THE RECEIPT — ⏳ on arrival, ✅ when the threaded reply lands (docs/SPEC_discord_receipt.md)."""
from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py"


@pytest.fixture(scope="module")
def m():
    spec = importlib.util.spec_from_file_location("aedelgard_discord_receipt", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Msg:
    def __init__(self, fail=False):
        self.log = []
        self.fail = fail

    async def add_reaction(self, emoji):
        if self.fail:
            raise RuntimeError("forbidden")
        self.log.append(("add", emoji))

    async def remove_reaction(self, emoji, member):
        if self.fail:
            raise RuntimeError("forbidden")
        self.log.append(("remove", emoji, member))


class Chan:
    id = 77

    def __init__(self, fail=False):
        self.partials = {}
        self.sent = []
        self.fail = fail

    def get_partial_message(self, mid):
        return self.partials.setdefault(mid, Msg(self.fail))

    async def send(self, content=None, **kw):
        self.sent.append((content, kw))


def test_emoji_constants(m):
    assert m.HOURGLASS == "⏳" and m.DONE == "✅"


def test_receipts_kill_switch(m, monkeypatch):
    monkeypatch.delenv("AEDELGARD_DISCORD_RECEIPTS", raising=False)
    assert m.receipts_enabled() is True
    for off in ("0", "false", "off", "OFF"):
        monkeypatch.setenv("AEDELGARD_DISCORD_RECEIPTS", off)
        assert m.receipts_enabled() is False
    monkeypatch.setenv("AEDELGARD_DISCORD_RECEIPTS", "1")
    assert m.receipts_enabled() is True


def test_mark_received_adds_hourglass(m):
    msg = Msg()
    asyncio.run(m.mark_received(msg))
    assert msg.log == [("add", "⏳")]


def test_mark_received_never_raises(m):
    asyncio.run(m.mark_received(Msg(fail=True)))


def test_mark_answered_swaps_hourglass_for_check(m):
    ch = Chan()
    asyncio.run(m.mark_answered(ch, "123", "ME"))
    assert ch.partials[123].log == [("remove", "⏳", "ME"), ("add", "✅")]


def test_mark_answered_without_bot_user_still_adds_check(m):
    ch = Chan()
    asyncio.run(m.mark_answered(ch, "123", None))
    assert ch.partials[123].log == [("add", "✅")]


def test_mark_answered_ignores_bad_ids_and_never_raises(m):
    ch = Chan()
    asyncio.run(m.mark_answered(ch, "abc", "ME"))
    asyncio.run(m.mark_answered(ch, "", "ME"))
    assert ch.partials == {}
    asyncio.run(m.mark_answered(Chan(fail=True), "5", "ME"))


class _Self:
    def __init__(self, m, ch, interaction=None, client=None):
        self.pending = m.PendingInteractions()
        if interaction is not None:
            self.pending.put("c1", interaction)
        self._ch = ch
        if client is not None:
            self.client = client

    def _stop_typing(self, conv):
        pass

    async def _resolve_channel(self, conv):
        return self._ch


class _Client:
    user = "BOT"


def test_threaded_reply_marks_answered(m, monkeypatch):
    monkeypatch.delenv("AEDELGARD_DISCORD_RECEIPTS", raising=False)
    ch = Chan()
    asyncio.run(m.DiscordWorker._deliver(_Self(m, ch, client=_Client()), "c1", "hi", reply_to="42"))
    assert ch.partials[42].log == [("remove", "⏳", "BOT"), ("add", "✅")]


def test_threaded_reply_without_client_attr_still_works(m, monkeypatch):
    monkeypatch.delenv("AEDELGARD_DISCORD_RECEIPTS", raising=False)
    ch = Chan()
    asyncio.run(m.DiscordWorker._deliver(_Self(m, ch), "c1", "hi", reply_to="42"))
    assert ch.partials[42].log == [("add", "✅")]


def test_unthreaded_send_touches_no_reactions(m, monkeypatch):
    monkeypatch.delenv("AEDELGARD_DISCORD_RECEIPTS", raising=False)
    ch = Chan()
    asyncio.run(m.DiscordWorker._deliver(_Self(m, ch, client=_Client()), "c1", "hi"))
    assert ch.partials == {}
    assert ch.sent


def test_kill_switch_silences_answered_mark(m, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DISCORD_RECEIPTS", "0")
    ch = Chan()
    asyncio.run(m.DiscordWorker._deliver(_Self(m, ch, client=_Client()), "c1", "hi", reply_to="42"))
    assert ch.partials == {}


def test_on_message_calls_mark_received_after_notify():
    src = SERVER.read_text(encoding="utf-8")
    body = src.split("async def _on_message", 1)[1].split("\n    # ──", 1)[0]
    assert "mark_received(message)" in body
    assert body.index('notify("message"') < body.index("mark_received(message)")
    assert "receipts_enabled()" in body
