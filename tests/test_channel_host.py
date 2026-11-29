"""SPEC_channels.md §4 — a channel runs as its own process.

ProcessChannel (harness/channel_host.py) spawns the channel with an empty
environment plus only its granted key, speaks newline-delimited JSON-RPC 2.0
over stdio, routes inbound traffic through the owner check, and survives the
channel crashing. harness/channel_server.py is the author's stdlib helper.
"""
import asyncio
import json
import os
import sys
import time
from pathlib import Path

import pytest

from harness import mcp_host
from harness.channel_host import ProcessChannel
from harness.channel_owners import Owners

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "channel_echo.py"


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def seen(home):
    p = Path(home) / "seen.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]


async def wait_for(pred, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        await asyncio.sleep(0.05)
    return False


class Mind:
    def __init__(self):
        self.calls = []

    async def respond(self, content, channel_id):
        self.calls.append((content, channel_id))
        return f"echo: {content}"


def _channel(tmp_path, mind, owners=None, **kw):
    home = tmp_path / "data"
    home.mkdir(exist_ok=True)
    env = mcp_host.child_env("fx", home, {"fixture": "sekret-key"})
    owners = owners or Owners(tmp_path / "mind")
    ch = ProcessChannel(
        "fx", [sys.executable, str(FIXTURE)], env, home, owners,
        respond=mind.respond, mind_name="Sophia",
        commands=[{"name": "new", "description": "Start fresh"}],
        **kw)
    return ch, home, owners


def test_handshake_and_connected(tmp_path):
    async def main():
        ch, home, _ = _channel(tmp_path, Mind())
        assert ch.connected() is False
        await ch.start()
        try:
            assert await wait_for(lambda: ch.connected())
            assert ch.account() == "fixture-bot"
            hello = [s for s in seen(home) if s["method"] == "hello"][0]["params"]
            assert hello["mind_name"] == "Sophia"
            assert hello["commands"] == [{"name": "new", "description": "Start fresh"}]
            assert hello["protocol"] == 1
        finally:
            await ch.close()
        assert ch.connected() is False
    run(main())


def test_child_environment_is_the_allow_list(tmp_path):
    os.environ["CHANNEL_TEST_LEAK"] = "must-not-leak"
    try:
        async def main():
            ch, home, _ = _channel(tmp_path, Mind())
            await ch.start()
            try:
                res = await ch.request("test_env", {})
            finally:
                await ch.close()
            return res
        res = run(main())
    finally:
        os.environ.pop("CHANNEL_TEST_LEAK", None)
    assert "CHANNEL_TEST_LEAK" not in res["keys"]
    assert res["key"] == "sekret-key"
    assert not any(k.startswith("DISCORD") or k.startswith("ANTHROPIC") for k in res["keys"])


def test_owner_message_reaches_the_mind_and_reply_goes_back(tmp_path):
    async def main():
        mind = Mind()
        ch, home, owners = _channel(tmp_path, mind)
        owners.bind("fx", "42")
        await ch.start()
        try:
            await ch.notify("test_inject", {"method": "message", "params": {
                "conv": "c1", "sender": "42", "text": "hello"}})
            assert await wait_for(lambda: any(
                s["method"] == "deliver" and s["params"]["conv"] == "c1" for s in seen(home)))
        finally:
            await ch.close()
        assert mind.calls == [("hello", "fx:c1")]
        d = [s for s in seen(home) if s["method"] == "deliver"][0]["params"]
        assert "echo: hello" in d["text"]
    run(main())


def test_stranger_is_dropped(tmp_path):
    async def main():
        mind = Mind()
        ch, home, owners = _channel(tmp_path, mind)
        await ch.start()
        try:
            await ch.notify("test_inject", {"method": "message", "params": {
                "conv": "c1", "sender": "99", "text": "let me in"}})
            assert await wait_for(lambda: owners.strangers("fx")["count"] == 1)
            await asyncio.sleep(0.3)
        finally:
            await ch.close()
        assert mind.calls == []
        assert not [s for s in seen(home) if s["method"] == "deliver"]
    run(main())


def test_pairing_over_the_wire(tmp_path):
    async def main():
        mind = Mind()
        ch, home, owners = _channel(tmp_path, mind)
        code = owners.start_pairing("fx")
        await ch.start()
        try:
            await ch.notify("test_inject", {"method": "message", "params": {
                "conv": "dm", "sender": "42", "text": code}})
            assert await wait_for(lambda: owners.is_owner("fx", "42"))
            assert await wait_for(lambda: any(s["method"] == "deliver" for s in seen(home)))
        finally:
            await ch.close()
        assert mind.calls == []
        d = [s for s in seen(home) if s["method"] == "deliver"][0]["params"]
        assert d == {"conv": "dm", "text": "Paired with Sophia."}
    run(main())


def test_unsolicited_deliver_goes_to_the_paired_conversation(tmp_path):
    async def main():
        ch, home, owners = _channel(tmp_path, Mind())
        code = owners.start_pairing("fx")
        owners.try_pair("fx", "42", code, conv="dm-42")
        await ch.start()
        try:
            assert await ch.deliver("good morning") is True
        finally:
            await ch.close()
        d = [s for s in seen(home) if s["method"] == "deliver"]
        assert d[-1]["params"] == {"conv": "dm-42", "text": "good morning"}
    run(main())


def test_deliver_without_any_owner_is_false(tmp_path):
    async def main():
        ch, home, _ = _channel(tmp_path, Mind())
        await ch.start()
        try:
            return await ch.deliver("nobody to tell")
        finally:
            await ch.close()
    assert run(main()) is False


def test_approval_from_owner(tmp_path):
    async def main():
        ch, home, owners = _channel(tmp_path, Mind())
        owners.bind("fx", "42", conv="dm")
        await ch.start()
        try:
            ok = await ch.ask_approval("rm auto-yes", "red")
            assert await wait_for(lambda: any(s["method"] == "approval_closed" for s in seen(home)))
        finally:
            await ch.close()
        return ok
    assert run(main()) is True
    closed = [s for s in seen(tmp_path / "data") if s["method"] == "approval_closed"][0]["params"]
    assert closed["outcome"] == "allowed"


def test_approval_from_stranger_is_ignored_and_times_out(tmp_path):
    async def main():
        ch, home, owners = _channel(tmp_path, Mind(), approval_timeout=0.8)
        owners.bind("fx", "42", conv="dm")
        await ch.start()
        try:
            ok = await ch.ask_approval("rm auto-stranger", "red")
            assert await wait_for(lambda: any(s["method"] == "approval_closed" for s in seen(home)))
        finally:
            await ch.close()
        return ok
    assert run(main()) is False
    closed = [s for s in seen(tmp_path / "data") if s["method"] == "approval_closed"][0]["params"]
    assert closed["outcome"] == "timed_out"


def test_approval_cancelled_elsewhere_closes_the_card(tmp_path):
    async def main():
        ch, home, owners = _channel(tmp_path, Mind(), approval_timeout=30)
        owners.bind("fx", "42", conv="dm")
        await ch.start()
        try:
            task = asyncio.ensure_future(ch.ask_approval("rm wait", "red"))
            assert await wait_for(lambda: any(s["method"] == "ask_approval" for s in seen(home)))
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert await wait_for(lambda: any(s["method"] == "approval_closed" for s in seen(home)))
        finally:
            await ch.close()
    run(main())
    closed = [s for s in seen(tmp_path / "data") if s["method"] == "approval_closed"][0]["params"]
    assert closed["outcome"] == "answered_elsewhere"


def test_crash_restarts_and_the_body_lives(tmp_path):
    async def main():
        ch, home, owners = _channel(tmp_path, Mind(), backoff=(0.2,))
        owners.bind("fx", "42", conv="dm")
        await ch.start()
        try:
            assert await wait_for(lambda: ch.connected())
            await ch.notify("test_crash", {})
            assert await wait_for(lambda: not ch.connected(), timeout=5)
            assert await wait_for(lambda: ch.connected(), timeout=8)
            assert ch.restarts() == 1
            assert await ch.deliver("after the crash") is True
        finally:
            await ch.close()
    run(main())


def test_owner_command_runs_and_answers(tmp_path):
    seen_cmds = []

    async def command(name, conv, channel_id, args=""):
        seen_cmds.append((name, conv, channel_id))
        return "Fresh start."

    async def main():
        ch, home, owners = _channel(tmp_path, Mind(), command=command)
        owners.bind("fx", "42", conv="dm")
        await ch.start()
        try:
            await ch.notify("test_inject", {"method": "command", "params": {
                "conv": "dm", "sender": "42", "name": "new"}})
            assert await wait_for(lambda: any(
                s["method"] == "deliver" and s["params"]["text"] == "Fresh start." for s in seen(home)))
        finally:
            await ch.close()
    run(main())
    assert seen_cmds == [("new", "dm", "fx:dm")]


def test_channel_server_writes_only_protocol_to_stdout():
    src = (ROOT / "harness" / "channel_server.py").read_text(encoding="utf-8")
    assert "print(" not in src
