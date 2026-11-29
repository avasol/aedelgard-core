"""The last inch of a slash command (2026-10-13).

A deferred slash interaction is answered via ``interaction.followup.send``.
discord.py's webhook ``send`` treats ``files=None`` as a sequence and raises
``TypeError: 'NoneType' object is not iterable`` — unlike ``Messageable.send``,
which tolerates ``None``.  The extension passed ``files=files_arg or None``,
so EVERY slash reply without an attachment crashed in ``deliver`` and the
user's "thinking…" starved to death (witnessed live via strace on /status,
2026-10-13).

These tests drive the real ``DiscordWorker._deliver`` with fakes that mirror
the real library's strictness: ``followup.send`` refuses ``files=None``.
"""
from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py"


def _load():
    spec = importlib.util.spec_from_file_location("aedelgard_discord_slash", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def m():
    return _load()


class StrictFollowup:
    """Mirrors discord.py Webhook.send: files=None is a TypeError."""

    def __init__(self):
        self.sent = []

    async def send(self, content=None, **kw):
        if "files" in kw and kw["files"] is not None:
            list(kw["files"])  # must be iterable
        elif "files" in kw and kw["files"] is None:
            raise TypeError("'NoneType' object is not iterable")
        self.sent.append((content, kw))


class FakeInteraction:
    def __init__(self):
        self.followup = StrictFollowup()


class FakeChannel:
    def __init__(self):
        self.sent = []

    async def send(self, content=None, **kw):
        # Messageable.send tolerates files=None, but iterates a real sequence.
        if kw.get("files") is not None:
            list(kw["files"])
        self.sent.append((content, kw))


def _worker(m, channel):
    w = object.__new__(m.DiscordWorker)
    w.pending = m.PendingInteractions()
    w._stop_typing = lambda conv: None

    async def _resolve(conv):
        return channel

    w._resolve_channel = _resolve
    return w


def test_slash_reply_without_attachments_reaches_the_followup(m):
    """The /status case: deferred interaction, text reply, no files."""
    channel = FakeChannel()
    w = _worker(m, channel)
    inter = FakeInteraction()
    w.pending.put("123", inter)
    asyncio.run(w._deliver("123", "all well, my Lord"))
    assert inter.followup.sent, "slash reply never reached interaction.followup"
    assert inter.followup.sent[0][0] == "all well, my Lord"


def test_slash_reply_with_attachment_sends_files(m, monkeypatch):
    channel = FakeChannel()
    w = _worker(m, channel)
    inter = FakeInteraction()
    w.pending.put("123", inter)
    monkeypatch.setattr(
        m, "files_from_attachments", lambda a, cap, **kw: ([("x.txt", b"hi", None)], [])
    )
    asyncio.run(w._deliver("123", "with a file", [{"name": "x.txt"}]))
    assert inter.followup.sent
    files = inter.followup.sent[0][1].get("files")
    assert files, "attachment was dropped from the slash reply"


def test_plain_delivery_without_attachments_still_sends(m):
    """No pending interaction: ordinary channel delivery must keep working."""
    channel = FakeChannel()
    w = _worker(m, channel)
    asyncio.run(w._deliver("123", "ordinary message"))
    assert channel.sent and channel.sent[0][0] == "ordinary message"


def test_long_slash_reply_chunks_follow_to_the_channel(m):
    """First chunk answers the interaction; the rest go to the channel —
    none of them may pass files=None to a strict sender."""
    channel = FakeChannel()
    w = _worker(m, channel)
    inter = FakeInteraction()
    w.pending.put("123", inter)
    asyncio.run(w._deliver("123", "x" * 4500))
    assert inter.followup.sent, "first chunk missed the interaction"
    assert channel.sent, "continuation chunks missed the channel"
