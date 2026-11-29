"""SPEC_channels.md C1 — the ChannelHub in core.

The hub owns delivery and approvals; the scheduler and the job watcher speak
only to the hub; Discord is one registered channel among possibly many. The web
chat journal ('tower') ALWAYS receives unsolicited messages (the unbroken
thread), whether or not an external channel also does.
"""
import asyncio
from pathlib import Path

import pytest

from harness import events as _events
from harness.channels import ChannelHub, deliver_local
from harness.response_status import present

ROOT = Path(__file__).resolve().parents[1]


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class FakeJournal:
    def __init__(self):
        self.items = []

    def append(self, role, content, channel, meta=None):
        self.items.append({"role": role, "content": content, "channel": channel,
                           "meta": meta})


class FakeChannel:
    def __init__(self, name, connected=True, answer=None, boom=False, delay=0.0):
        self.name = name
        self._connected = connected
        self.sent = []
        self.asked = []
        self._answer = answer
        self._boom = boom
        self._delay = delay

    def connected(self):
        return self._connected

    async def deliver(self, text):
        if self._boom:
            raise RuntimeError("channel down")
        self.sent.append(text)
        return True


class AskingChannel(FakeChannel):
    async def ask_approval(self, command, tier):
        self.asked.append((command, tier))
        if self._delay:
            await asyncio.sleep(self._delay)
        return self._answer


def _hub(journal=None):
    j = journal if journal is not None else FakeJournal()
    return ChannelHub(journal_getter=lambda: j), j


# ── delivery ────────────────────────────────────────────────────────────────

def test_no_channels_files_to_tower_journal_with_event_header():
    hub, j = _hub()
    delivered = run(hub.deliver("good morning", event="morning"))
    assert delivered == []
    assert len(j.items) == 1
    item = j.items[0]
    assert item["channel"] == "tower"
    assert item["role"] == "assistant"
    assert item["content"] == _events.apply("morning", "good morning")


def test_registered_channel_gets_presented_text_and_journal_still_filed():
    hub, j = _hub()
    ch = FakeChannel("discord")
    hub.register(ch)
    delivered = run(hub.deliver("good morning", event="morning"))
    assert delivered == ["discord"]
    assert ch.sent == [present(_events.apply("morning", "good morning"))]
    assert len(j.items) == 1 and j.items[0]["channel"] == "tower"


def test_presented_false_sends_raw_text():
    hub, _ = _hub()
    ch = FakeChannel("discord")
    hub.register(ch)
    run(hub.deliver("job 42 finished", presented=False))
    assert ch.sent == ["job 42 finished"]


def test_default_place_and_first_connected_fallback():
    hub, _ = _hub()
    a, b = FakeChannel("a"), FakeChannel("b")
    hub.register(a)
    hub.register(b)
    run(hub.deliver("x", presented=False))
    assert a.sent == ["x"] and b.sent == []  # first registered wins by default
    hub.set_default("b")
    run(hub.deliver("y", presented=False))
    assert b.sent == ["y"] and a.sent == ["x"]


def test_disconnected_default_falls_back_to_next_connected():
    hub, _ = _hub()
    a, b = FakeChannel("a", connected=False), FakeChannel("b")
    hub.register(a)
    hub.register(b)
    hub.set_default("a")
    assert run(hub.deliver("z", presented=False)) == ["b"]
    assert b.sent == ["z"] and a.sent == []


def test_failing_channel_never_raises_and_journal_survives():
    hub, j = _hub()
    hub.register(FakeChannel("bad", boom=True))
    assert run(hub.deliver("still here", presented=False)) == []
    assert len(j.items) == 1


def test_unregister_and_names():
    hub, _ = _hub()
    hub.register(FakeChannel("a"))
    hub.register(FakeChannel("b"))
    assert hub.names() == ["a", "b"]
    hub.unregister("a")
    assert hub.names() == ["b"]
    hub.register(FakeChannel("b"))  # re-register replaces, never duplicates
    assert hub.names() == ["b"]


def test_no_journal_does_not_raise():
    hub = ChannelHub(journal_getter=lambda: None)
    ch = FakeChannel("a")
    hub.register(ch)
    assert run(hub.deliver("m", presented=False)) == ["a"]


def test_deliver_local_contract():
    j = FakeJournal()
    assert deliver_local(j, "msg") is True
    assert deliver_local(None, "msg") is False
    assert deliver_local(j, "") is False


# ── approvals ───────────────────────────────────────────────────────────────

def test_approval_without_capable_channel_is_denied():
    hub, _ = _hub()
    hub.register(FakeChannel("plain"))  # no ask_approval
    assert run(hub.request_approval("rm -rf x", "red")) is False


def test_approval_answer_is_returned():
    hub, _ = _hub()
    ch = AskingChannel("discord", answer=True)
    hub.register(ch)
    assert run(hub.request_approval("rm x", "red")) is True
    assert ch.asked == [("rm x", "red")]


def test_approval_first_answer_wins_across_channels():
    hub, _ = _hub()
    slow = AskingChannel("slow", answer=False, delay=0.5)
    fast = AskingChannel("fast", answer=True, delay=0.01)
    hub.register(slow)
    hub.register(fast)
    assert run(hub.request_approval("cmd", "red")) is True
    assert slow.asked and fast.asked


def test_approval_skips_disconnected_channels():
    hub, _ = _hub()
    off = AskingChannel("off", connected=False, answer=True)
    hub.register(off)
    assert run(hub.request_approval("cmd", "red")) is False
    assert off.asked == []


# ── wiring: the scheduler and job watcher speak only to the hub ─────────────

def test_scheduler_delivers_through_hub():
    from harness.scheduler import Scheduler

    s = Scheduler.__new__(Scheduler)
    calls = []

    class H:
        async def deliver(self, message, event=None, presented=True):
            calls.append((message, event, presented))
            return []

    s.hub = H()
    run(s._deliver("hello", channel_id="morning"))
    assert calls == [("hello", "morning", True)]
    assert not hasattr(Scheduler, "_send_to_discord")


def test_job_watcher_delivers_raw_through_hub():
    from harness.job_watcher import JobWatcher

    w = JobWatcher.__new__(JobWatcher)
    calls = []

    class H:
        async def deliver(self, message, event=None, presented=True):
            calls.append((message, event, presented))
            return []

    w.hub = H()
    run(w._deliver("job done"))
    assert calls == [("job done", None, False)]
    assert not hasattr(JobWatcher, "_send_to_discord")


def test_scheduler_and_watcher_hold_no_discord_plumbing():
    for rel in ("harness/scheduler.py", "harness/job_watcher.py"):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert "get_dm_channel" not in src, rel
        assert "self.bot" not in src, rel
        assert "DISCORD_CHANNEL_ID" not in src, rel


def test_scheduler_builds_its_own_hub_when_none_given(tmp_path):
    from harness.scheduler import Scheduler

    class A:
        journal = None

    s = Scheduler(agent=A(), config_dir=str(tmp_path), memory_dir=str(tmp_path))
    assert isinstance(s.hub, ChannelHub)


def test_boot_shares_one_hub():
    src = (ROOT / "harness/boot.py").read_text(encoding="utf-8")
    assert "ChannelHub(" in src
    assert "agent.channels" in src


def test_old_scheduler_import_still_works():
    from harness.scheduler import _deliver_local  # noqa: F401  (back-compat)


# ── the Discord adapter ─────────────────────────────────────────────────────

class FakeMessageable:
    def __init__(self):
        self.sent = []
        self.id = 7

    async def send(self, text, **kw):
        self.sent.append(text)


def test_discord_channel_chunks_and_reports():
    pytest.importorskip("discord")
    from discord_bot.bot import DiscordChannel, MAX_DISCORD_LENGTH

    target = FakeMessageable()

    async def get_dm():
        return target

    ch = DiscordChannel(get_dm)
    assert ch.name == "discord"
    assert ch.connected() is False
    ch.mark_ready()
    assert ch.connected() is True
    long = ("line\n" * 1000)
    assert run(ch.deliver(long)) is True
    assert len(target.sent) > 1
    assert all(len(c) <= MAX_DISCORD_LENGTH for c in target.sent)
    assert "".join(c.replace("\n", "") for c in target.sent) == long.replace("\n", "")


def test_discord_channel_without_target_returns_false():
    pytest.importorskip("discord")
    from discord_bot.bot import DiscordChannel

    async def get_dm():
        return None

    ch = DiscordChannel(get_dm)
    ch.mark_ready()
    assert run(ch.deliver("x")) is False


def test_bot_registers_with_hub_and_routes_approvals_through_it():
    src = (ROOT / "discord_bot/bot.py").read_text(encoding="utf-8")
    assert "register(" in src
    assert "request_approval" in src
    assert "agent.approval_callback = approval_callback" not in src
