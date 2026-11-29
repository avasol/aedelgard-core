"""THE CARDS COME HOME — acceptance tests (written before the change).

Field wound (crossing rehearsal 2026-10-12): the owner asked the body, over a
paired Discord channel, to run a red-tier command. No approval card appeared
on Discord; the gate fail-closed with "no approval callback", though the
Discord channel implements ask_approval (buttons) and the hub owns approvals.
Cause: a channel turn (and a scheduled turn) has no progress pipe, and the
agent only knew the console callback. The hub was never asked.

Fix: with no progress pipe, the agent asks the hub FIRST when a connected
channel can ask; else the console callback; else denied. Fail-closed stands:
only an explicit allow runs the command.
"""
import asyncio

from harness.channels import ChannelHub


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


class Asking:
    def __init__(self, name="discord", answer=True, connected=True):
        self.name = name
        self._answer = answer
        self._connected = connected
        self.asked = []

    def connected(self):
        return self._connected

    async def deliver(self, text):
        return True

    async def ask_approval(self, command, tier):
        self.asked.append((command, tier))
        return self._answer


class Mute:
    name = "mute"

    def connected(self):
        return True

    async def deliver(self, text):
        return True


def _hub(*channels):
    hub = ChannelHub(journal_getter=lambda: None)
    for c in channels:
        hub.register(c)
    return hub


class Stub:
    """Just the attributes ask_without_pipe reads off the agent."""

    def __init__(self, channels=None, callback=None):
        self.channels = channels
        self.approval_callback = callback


def _ask(stub, cmd="rm -f /tmp/x", tier="red"):
    from harness.agent import ask_without_pipe
    return run(ask_without_pipe(stub, cmd, tier))


# ── the hub knows whether it can ask ──────────────────────────────

def test_hub_can_ask_only_with_a_connected_asking_channel():
    assert _hub().can_ask() is False
    assert _hub(Mute()).can_ask() is False
    assert _hub(Asking(connected=False)).can_ask() is False
    assert _hub(Mute(), Asking()).can_ask() is True


# ── the routing with no progress pipe ─────────────────────────────

def test_channel_card_allows():
    ch = Asking(answer=True)
    assert _ask(Stub(_hub(ch))) is True
    assert ch.asked == [("rm -f /tmp/x", "red")]


def test_channel_card_denies():
    ch = Asking(answer=False)
    assert _ask(Stub(_hub(ch))) is False
    assert ch.asked


def test_hub_is_asked_before_the_console():
    ch = Asking(answer=True)
    called = []

    async def console(cmd, tier):
        called.append(cmd)
        return False

    assert _ask(Stub(_hub(ch), console)) is True
    assert called == []


def test_console_when_no_channel_can_ask():
    called = []

    async def console(cmd, tier):
        called.append(cmd)
        return True

    assert _ask(Stub(_hub(Mute()), console)) is True
    assert called == ["rm -f /tmp/x"]


def test_no_surface_at_all_is_denied():
    assert _ask(Stub(_hub(Mute()), None)) is False
    assert _ask(Stub(None, None)) is False


def test_a_non_hub_channels_attribute_is_ignored():
    async def console(cmd, tier):
        return True
    assert _ask(Stub(object(), console)) is True


def test_a_failing_hub_fails_closed():
    class Broken(Asking):
        async def ask_approval(self, command, tier):
            raise RuntimeError("socket gone")
    assert _ask(Stub(_hub(Broken()))) is False


# ── wiring: both red gates in the agent use the helper ────────────

def test_agent_red_gates_route_through_the_helper():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "harness" / "agent.py").read_text(
        encoding="utf-8")
    # the run_shell red gate and the shared _ask closure both ask one way
    # (SPEC_convoy5 A1.7); the console path still goes through the helper
    assert src.count("ask_human(self,") >= 2
    assert "ask_without_pipe(" in src
    # the no-surface denial names what was missing, honestly
    assert "no approval surface" in src
