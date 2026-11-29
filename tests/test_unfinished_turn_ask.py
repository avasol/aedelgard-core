"""THE UNFINISHED TURN — the receipt must name what the turn was answering.

Wound (2026-11-02): the checkpoint machinery already exists and already fires
(harness/inflight.py, "THE UNLOST TURN", 2026-09-28, commit cb68a04). What it
does NOT do is tell a woken mind what the dead turn was *for*. `user_head` is
captured at begin() and is rendered by the sibling module for turns cut off in
OTHER channels (live_turn_notice.build_interrupted) — but the in-channel
receipt, the common case, prints the trail and never the ask. So a mind can wake
to a checkpoint showing twenty tool calls and still not know the question.

Second defect, measured on the live body: 27 of 92 checkpoints carry zero steps,
yet the receipt announces "INTERRUPTED mid-work ... the work above stands" — a
false assurance for a turn that opened and did nothing. Verified-by-substance
rule: a receipt must not assert work that does not exist.
"""

from harness.inflight import render_advisory


def _rec(**kw):
    base = {
        "turn": "t1",
        "channel": "chan",
        "started_at": "2026-11-02T18:13:56+00:00",
        "updated_at": "2026-11-02T18:19:41+00:00",
        "user_head": "Cut the unfinished-turn flag",
        "steps": [{"n": 1, "tool": "run_shell",
                   "at": "2026-11-02T18:14:00+00:00", "ok": True}],
        "_path": "/x/debug/inflight/chan_t1.json",
    }
    base.update(kw)
    return base


def test_receipt_names_the_ask():
    """The one promised line: here is what it was for."""
    adv = render_advisory(_rec())
    assert "Cut the unfinished-turn flag" in adv


def test_receipt_names_the_ask_for_a_zero_step_turn_too():
    adv = render_advisory(_rec(steps=[]))
    assert "Cut the unfinished-turn flag" in adv


def test_zero_step_turn_is_not_claimed_to_be_mid_work():
    """No work exists, so nothing 'stands' — the receipt must not assert it."""
    adv = render_advisory(_rec(steps=[]))
    assert "the work above stands" not in adv


def test_zero_step_turn_still_refuses_the_barely_started_excuse():
    """Honest in both directions: nothing was done, and that is not a defence."""
    adv = render_advisory(_rec(steps=[]))
    assert "barely" in adv.lower()


def test_mid_work_turn_keeps_its_contract():
    """The existing guarantees survive the change unweakened."""
    adv = render_advisory(_rec())
    assert "INTERRUPTED" in adv and "did NOT finish" in adv
    assert "Do NOT claim you had not started" in adv
    assert "run_shell" in adv and "/x/debug/inflight/chan_t1.json" in adv


def test_no_user_head_renders_no_dangling_quote():
    adv = render_advisory(_rec(user_head=""))
    assert "It was answering" not in adv
