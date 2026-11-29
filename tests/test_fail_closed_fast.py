"""FAIL-CLOSED FAST — a card that no surface can show must not hold a turn.

I-015 ruled 2026-11-03 (the operator's ruling: fail-closed fast).

THE WOUND, measured (2026-11-03, the 14:00 ambient reflection tick):
    card raised   14:10:13
    turn killed   14:30:18  = turn start 14:00:18 + _AGENT_TURN_DEADLINE 1800s
                            — and 595 s BEFORE the card's own deadline
                            (ui_approval.timeout_minutes = 30).
No `🔴 Approval <id>` resolution line exists for that card, while every card
that WAS answered that day logged one. The turn spent its whole budget waiting
on a gate, and was then cancelled mid-wait, so the mind never learned whether
the command was allowed, denied, or unheard.

THE ROOT CAUSE, read at source — the mask is `progress is not None`.
`ask_human()` (harness/agent.py) routes to the full card gate when

    if progress is not None or can_ask:

but `progress` is NOT a human surface. The scheduler's silent turns pass
`progress=_beat` — an ACTIVITY WATCHDOG for `_agent_deadline`, whose entire
body is `clock["t"] = time.monotonic()`. It accepts every event and draws
nothing. So a silent turn is routed to a card gate that registers the gate in
`_pending` (reachable only from the Tower/Edge, which no one is watching at
03:00 or during a reflection tick) and waits the FULL `timeout_minutes()`
before timing out. `can_ask` was already the honest test; the `progress is not
None` disjunct is what makes "no surface" unreachable in the silent case.

THE CUT (option a, the operator's ruling): when NO surface can actually show the card
— no progress pipe that a human is watching, no asking hub — the gate does not
wait. It fail-closes IMMEDIATELY with a named outcome, so the turn keeps the
time it would have spent waiting, and the mind is told plainly that no surface
answered rather than left believing a timeout was a refusal.

WHAT IS *NOT* CHANGED: an interactive turn (Tower, Discord, Edge — any of them
carrying a real progress pipe or an asking hub) still asks, waits, and may be
answered. Fail-closed is unchanged: only an explicit allow ever runs a command.
A DEFCON/red command on a surface-less turn still does NOT run.

PROTECTED: these tests may only ever be made stricter.
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import agent as A  # noqa: E402
from harness import ui_approval  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_registry():
    ui_approval._pending.clear()
    ui_approval._closed.clear()
    yield
    ui_approval._pending.clear()
    ui_approval._closed.clear()


class _Bare:
    """An agent with no hub and no console approval callback."""
    def __init__(self):
        self.channels = None
        self.approval_callback = None


def _watchdog():
    """The scheduler's silent-turn pipe: accepts events, draws nothing.

    This mirrors `_send_agent_silent`/`_send_agent` — a monotonic clock bump
    for `_agent_deadline`, not a human surface — INCLUDING the marker the
    scheduler applies, so the test exercises the real route rather than a
    simulant that would pass while the scheduler regressed.
    """
    clock = {"t": None}

    def _beat(*a, **k):
        clock["t"] = time.monotonic()

    return A.watchdog_progress(_beat)


def run(coro):
    return asyncio.run(coro)


# ── the wound: a watchdog pipe is not a surface ──────────────────────────

class TestNoSurfaceFailClosesFast:
    def test_a_watchdog_pipe_does_not_wait_the_full_card(self, monkeypatch):
        """THE 14:00 WOUND. A silent turn must not spend its budget waiting."""
        monkeypatch.setenv("APPROVAL_TIMEOUT_MINUTES", "5")  # would be 300 s
        t0 = time.monotonic()
        out = run(A.ask_human(_Bare(), "rm -rf /etc/nginx", "defcon",
                              _watchdog()))
        elapsed = time.monotonic() - t0
        assert out == "no_surface", (
            f"expected an immediate no-surface verdict, got {out!r}")
        assert elapsed < 1.0, (
            f"the gate waited {elapsed:.1f}s on a surface that cannot answer — "
            f"this is the wound: the turn's budget dies before the card's "
            f"deadline, so the mind never learns the outcome")

    def test_a_watchdog_pipe_with_no_hub_leaves_no_pending_gate(self):
        run(A.ask_human(_Bare(), "rm -rf /etc/nginx", "defcon", _watchdog()))
        assert ui_approval.pending_count() == 0, (
            "a gate no surface can draw must not be parked in the registry")

    def test_no_pipe_at_all_still_reports_no_surface(self):
        """The pre-existing branch, unchanged: no pipe, no hub, no callback."""
        assert run(A.ask_human(_Bare(), "rm -rf /etc/nginx", "defcon",
                               None)) == "no_surface"

    def test_a_no_surface_verdict_does_not_run_the_command(self, monkeypatch):
        """Fail-closed is the whole point — the verdict must never be 'allowed'."""
        monkeypatch.setenv("APPROVAL_TIMEOUT_MINUTES", "5")
        out = run(A.ask_human(_Bare(), "rm -rf /etc/nginx", "defcon",
                              _watchdog()))
        assert out != "allowed"


# ── the guard rail: a REAL surface must still be able to answer ──────────

class _AskingChannel:
    """A chat channel shaped like a real one (cf. tests/test_one_asking.py).

    `ChannelHub.can_ask()` requires `ask_approval` AND a connected() channel;
    `asking_channels()` requires `ask_approval_outcome` or `ask_approval` too.
    """
    name = "fx"

    def __init__(self, outcome="allowed", delay=0.01):
        self.outcome = outcome
        self.delay = delay
        self.asked = []

    def connected(self):
        return True

    async def deliver(self, text):
        return True

    async def ask_approval(self, command, tier):
        return (await self.ask_approval_outcome(command, tier)) == "allowed"

    async def ask_approval_outcome(self, command, tier):
        self.asked.append((command, tier))
        await asyncio.sleep(self.delay)
        return self.outcome


class _AskingAgent:
    def __init__(self, outcome="allowed"):
        from harness.channels import ChannelHub
        self.channels = ChannelHub()
        self.approval_callback = None
        self._channel = _AskingChannel(outcome=outcome)
        self.channels.register(self._channel)


class TestARealSurfaceStillAnswers:
    def test_an_asking_hub_can_still_allow(self):
        """An interactive turn (Tower/Discord/Edge) must be unaffected."""
        ag = _AskingAgent(outcome="allowed")
        assert run(A.ask_human(ag, "git push --force", "red", None)) == "allowed"

    def test_an_asking_hub_can_still_deny(self):
        ag = _AskingAgent(outcome="denied")
        assert run(A.ask_human(ag, "git push --force", "red", None)) == "denied"

    def test_a_live_progress_pipe_still_gets_a_card(self):
        """A genuine Tower pipe (emit draws it) must still be asked."""
        events = []

        async def emit(**ev):
            events.append(ev)

        from harness.channels import ChannelHub
        ag = _Bare()
        ag.channels = ChannelHub()
        ag.channels.register(_AskingChannel(outcome="allowed"))
        out = run(A.ask_human(ag, "rm x", "red", emit))
        assert out == "allowed"


# ── the honest outcome vocabulary is preserved ───────────────────────────

def test_no_surface_is_a_named_outcome_not_a_timeout():
    """The mind must be able to tell 'nobody could show the card' from
    'the card was shown and nobody answered' — the 2026-11-02 lesson."""
    out = run(A.ask_human(_Bare(), "rm x", "red", _watchdog()))
    assert out in ("no_surface", "denied", "failed")
    assert out != "timed_out", (
        "a card no surface could show is not a timeout — misreporting it as "
        "one is how silence got read as refusal")

# ── the regression guard: the scheduler must keep marking its pipes ──────

def test_the_scheduler_marks_its_silent_turn_watchdog_pipes():
    """If a future edit drops the marker, the 14:00 wound returns silently.

    The scheduler hands `_beat` to `respond()` on every silent tick; it MUST
    declare those pipes as watchdogs, or a red gate asks a card nothing can
    draw. Asserted against the scheduler's own source, so the guard cannot be
    satisfied by the test's own simulant.
    """
    import re
    src = (ROOT / "harness" / "scheduler.py").read_text()
    beats = re.findall(r"def _beat\(\*a, \*\*k\):", src)
    marked = re.findall(r"_beat = _watchdog_progress\(_beat\)", src)
    assert len(beats) == len(marked) >= 1, (
        f"{len(beats)} watchdog pipe(s) defined but only {len(marked)} marked — "
        f"every `_beat` handed to respond() must be marked")


def test_a_watchdog_marked_pipe_is_not_a_surface():
    assert A.progress_is_surface(_watchdog()) is False


def test_an_unmarked_pipe_is_still_assumed_to_be_a_surface():
    """Every interactive caller builds a fresh per-turn closure and marks
    nothing — their behaviour must not change."""
    def tower_pipe(**ev):
        return None
    assert A.progress_is_surface(tower_pipe) is True
