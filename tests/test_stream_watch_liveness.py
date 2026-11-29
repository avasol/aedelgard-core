"""The stream watchdog must report liveness, not silence (I-027).

Wound (field, repeatedly — the operator, 2026-11-05: "Tired of seeing this
time-out message especially as it never seems very stable or accurate. This
needs to be fixed once and for all!"):

The Tower's SSE stream watchdog (``tower/app.py::api_chat_events``) declared a
turn "abandoned" after ``TURN_STREAM_IDLE_MINUTES`` (10) of quiet — WITHOUT EVER
ASKING whether the turn was still running. Three consequences, each observed:

  * A live turn that was executing a long tool (a 600 s ``run_shell``) emitted
    no events for 10 minutes and was declared abandoned while it was working.
  * Worse, the declaration **killed the SSE stream**: the reply that landed
    afterwards was written to the journal but never delivered on screen — the
    chat had already hung up. "Its work is preserved in history" was literally
    true and the visible reply was lost.
  * The scheduler's watchdog (harness/scheduler.py `_agent_deadline`) measures
    DEADNESS with an idle window of **900 s** and a **1800 s** ceiling, and the
    provider read timeout alone is **600 s**. So Tower's 600 s was BELOW both —
    the UI killed turns the scheduler still considered healthy. Two watchdogs,
    two clocks, and the one that lied won.

Root class: the same wound as I-023 (a watchdog stating a cause it never
measured), but a surviving instance in a different body of water.

The fix: a PURE verdict — liveness, not silence — that both the Tower and the
Edge ask before saying anything.

  verdict = ended     when the turn is no longer running (honest, recoverable)
  verdict = stalled   when it is running but quiet past the genuine-stall bound
                      AND no tool is in progress
  verdict = live      otherwise — including "quiet because a tool is running"

A quiet live turn gets a HEARTBEAT (soft evidence), never a death sentence.

Red-first: the "live" and "heartbeat" assertions fail before the cut; the
"stalled"/"ended" guards pass both before and after.
"""

from __future__ import annotations

import pytest

from harness import stream_watch


# ── the verdict: liveness, not silence ──────────────────────────────────

def test_quiet_but_running_with_a_tool_in_progress_is_live():
    """The field case: a 600s run_shell emits nothing and is NOT abandoned."""
    v = stream_watch.verdict(running=True, quiet_s=9000, tool_in_progress=True)
    assert v == "live", v


def test_quiet_but_running_within_the_idle_window_is_live():
    v = stream_watch.verdict(running=True, quiet_s=60, tool_in_progress=False)
    assert v == "live", v


def test_running_and_quiet_past_the_stall_bound_with_no_tool_is_stalled():
    v = stream_watch.verdict(
        running=True, quiet_s=stream_watch.STALL_S + 1, tool_in_progress=False)
    assert v == "stalled", v


def test_a_finished_turn_is_ended_not_abandoned():
    """Machine truth: the turn is out of the agent's running set."""
    v = stream_watch.verdict(running=False, quiet_s=1, tool_in_progress=False)
    assert v == "ended", v


def test_verdict_never_raises_on_junk():
    for q in (None, "x", -5):
        try:
            stream_watch.verdict(running=True, quiet_s=q, tool_in_progress=False)
        except Exception as e:  # never raises — presentation must not break the mind
            pytest.fail(f"verdict raised on quiet_s={q!r}: {e}")


# ── the poll step: what to SAY on one idle tick ─────────────────────────

def test_live_quiet_tick_emits_a_heartbeat_not_a_death():
    step = stream_watch.next_poll(
        running=True, quiet_s=600, tool_in_progress=True,
        heartbeat_due=True)
    assert step["kind"] == "heartbeat", step
    assert "abandon" not in repr(step).lower()


def test_live_quiet_tick_waits_when_no_heartbeat_is_due():
    step = stream_watch.next_poll(
        running=True, quiet_s=60, tool_in_progress=False, heartbeat_due=False)
    assert step["kind"] == "wait", step


def test_stalled_tick_says_stalled_and_is_recoverable():
    step = stream_watch.next_poll(
        running=True, quiet_s=stream_watch.STALL_S + 5,
        tool_in_progress=False, heartbeat_due=False)
    assert step["kind"] == "stalled", step


def test_ended_tick_says_ended_for_history_recovery():
    step = stream_watch.next_poll(
        running=False, quiet_s=5, tool_in_progress=False, heartbeat_due=False)
    assert step["kind"] == "ended", step


def test_the_death_sentence_is_gone_from_the_watchdog():
    """The exact string the operator is tired of must be unreachable here."""
    assert "abandoned" not in stream_watch.next_poll(
        running=True, quiet_s=1, tool_in_progress=False,
        heartbeat_due=True)["kind"]


def test_the_stream_idle_default_is_not_below_the_provider_timeout():
    """Tower must not kill a turn the scheduler (900s idle) still calls healthy.

    The stream watchdog no longer measures a bare 600s quiet as death, but its
    heartbeat cadence must still sit far below the 600s provider read timeout
    so a genuinely live-but-quiet turn is visibly alive."""
    assert stream_watch.QUIET_HEARTBEAT_S <= 120, (
        "the heartbeat must be frequent enough to reassure within a provider call")
    assert stream_watch.STALL_S >= 900, (
        "the stall bound must not undercut the scheduler's own idle window")


# ── the surfaces ask the ONE verdict, and never say "abandoned" ─────────

def test_tower_stream_asks_liveness_not_silence():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "tower" / "app.py").read_text(encoding="utf-8")
    assert "stream_watch" in src and "turn_liveness" in src, (
        "the Tower stream must ask machine truth, not measure silence")
    assert "presumed abandoned" not in src, (
        "the death sentence must be gone from the Tower stream")
    assert "stream_ended" in src and "heartbeat" in src, (
        "the Tower stream emits honest endings and heartbeats")


def test_edge_stream_asks_the_same_verdict():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "tower" / "edge.py").read_text(encoding="utf-8")
    assert "stream_watch" in src and "turn_liveness" in src, (
        "the Edge stream must ask the same verdict as the Tower")
    assert "presumed abandoned" not in src, (
        "the death sentence must be gone from the Edge stream")


def test_chat_html_handles_the_honest_events():
    from pathlib import Path
    html = (Path(__file__).resolve().parent.parent / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    for kind in ("heartbeat", "stall", "stream_ended"):
        assert kind in html, f"chat.html must handle the {kind!r} event"
    assert "presumed abandoned" not in html


def test_quiet_heartbeat_is_frequent_and_names_active_tool():
    """When a turn is quiet inside a tool or provider call (e.g. 6m 47s), the
    operator must never be left guessing whether the turn is stalled or working
    in the background:
    1. QUIET_HEARTBEAT_S <= 15s so /api/chat/events emits a live heartbeat on
       every 15s SSE poll tick.
    2. tower/app.py::api_chat_events includes `tool` and `tool_s` from the open
       tool_start event on the turn record when emitting `heartbeat` (and
       /api/chat/active exposes `tool`, `tool_s`, and `quiet_s`).
    3. chat.html waitT ticker does not reset `lastEvt` on `heartbeat` (so the
       elapsed timer keeps counting) and renders the active tool or background
       liveness state instead of an ambiguous bare `the brain is weaving...`.
    """
    from pathlib import Path
    assert stream_watch.QUIET_HEARTBEAT_S <= 15.0, (
        f"QUIET_HEARTBEAT_S={stream_watch.QUIET_HEARTBEAT_S} is too slow; must be <= 15s"
    )
    app_src = (Path(__file__).resolve().parent.parent / "tower" / "app.py").read_text(encoding="utf-8")
    assert "tool_s" in app_src, "tower/app.py must report active tool_s in heartbeat and /api/chat/active"
    html = (Path(__file__).resolve().parent.parent / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    assert "ev.type!=='heartbeat'" in html or "ev.type !== 'heartbeat'" in html, (
        "chat.html must not reset lastEvt on heartbeat events so the elapsed timer stays truthful"
    )
