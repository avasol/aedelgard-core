"""WHOSE MOVE, SETTLED — docs/SPEC_whose_move_settled.md."""
import asyncio
import json

import pytest

from harness import assignments
from harness import completion_handoff as ch
from harness.scheduler import Scheduler
from tests.test_assignments import _marker, _phase  # noqa: F401
from tests.test_drone_service import setup  # noqa: F401

OK = '<task_outcome>{"state":"completed","evidence":"merged"}</task_outcome>'
ASK = ('<task_outcome>{"state":"completed","evidence":"merged",'
       '"awaiting_user":"the word Release"}</task_outcome>')


def run(c):
    return asyncio.new_event_loop().run_until_complete(c)


# ── S1 ──────────────────────────────────────────────────────────────────────

def test_awaiting_user_is_kept_on_the_outcome():
    out, clean = ch.parse_outcome("Report.\n" + ASK)
    assert out["state"] == "completed"
    assert out["awaiting_user"] == "the word Release"
    assert clean == "Report."


def test_outcome_without_awaiting_user_is_unchanged():
    out, _ = ch.parse_outcome("Report.\n" + OK)
    assert out == {"state": "completed", "evidence": "merged"}


def test_contract_teaches_awaiting_user():
    assert "awaiting_user" in ch.CONTRACT


# ── S2 ──────────────────────────────────────────────────────────────────────

def _review(tmp_path, replies, on_outcome=None):
    async def respond(p):
        return replies.pop(0)
    return run(ch.review("Review job x", respond, tmp_path, on_outcome=on_outcome))


def test_on_outcome_receives_the_outcome(tmp_path):
    seen = []
    text = _review(tmp_path, ["Done.\n" + ASK], seen.append)
    assert text == "Done."
    assert seen == [{"state": "completed", "evidence": "merged",
                     "awaiting_user": "the word Release"}]


def test_on_outcome_after_three_failures_is_needs_attention(tmp_path):
    seen = []
    _review(tmp_path, ["a", "b", "c"], seen.append)
    assert seen == [{"state": "needs_attention"}]


def test_settled_record_replays_the_saved_outcome(tmp_path):
    # Round 2: a delivery that failed after the review settled resets the job to
    # result_ready; the retry hits this cached record, so the SAVED outcome must
    # reach on_outcome again (never re-asking the mind) or Your move is lost.
    _review(tmp_path, ["Done.\n" + ASK])
    seen = []
    replies = ["never asked"]
    _review(tmp_path, replies, seen.append)
    assert replies == ["never asked"]
    assert seen == [{"state": "completed", "evidence": "merged",
                     "awaiting_user": "the word Release"}]


def test_settled_needs_attention_replays(tmp_path):
    _review(tmp_path, ["a", "b", "c"])
    seen = []
    _review(tmp_path, ["never asked"], seen.append)
    assert seen == [{"state": "needs_attention"}]


def test_legacy_record_without_saved_outcome_is_silent(tmp_path):
    import hashlib
    d = tmp_path / "reviews"
    d.mkdir(parents=True, exist_ok=True)
    (d / (hashlib.sha256("Review job x".encode()).hexdigest() + ".json")).write_text(
        json.dumps({"state": "completed", "attempts": 1, "response": "Old."}))
    seen = []
    assert _review(tmp_path, ["never asked"], seen.append) == "Old."
    assert seen == []


def test_raising_on_outcome_is_contained(tmp_path):
    def boom(o):
        raise RuntimeError("x")
    assert _review(tmp_path, ["Done.\n" + OK], boom) == "Done."


def test_on_outcome_is_optional(tmp_path):
    assert _review(tmp_path, ["Done.\n" + OK]) == "Done."


# ── S3 ──────────────────────────────────────────────────────────────────────

def test_retry_says_the_first_reply_was_not_delivered(tmp_path):
    prompts = []

    async def respond(p):
        prompts.append(p)
        return "no trailer" if len(prompts) == 1 else "Full report.\n" + OK
    run(ch.review("Review job y", respond, tmp_path))
    assert len(prompts) == 2
    assert "Your previous reply was not delivered" in prompts[1]
    assert "The user has not seen it" in prompts[1]
    assert "Continue" in prompts[1]
    assert "Your previous reply was not delivered" not in prompts[0]


# ── S4 ──────────────────────────────────────────────────────────────────────

def test_send_agent_message_settles_before_delivery(tmp_path, monkeypatch):
    from harness import drone_service
    monkeypatch.setattr(drone_service, "done_dir", lambda: str(tmp_path / "done"))
    order = []

    class Agent:
        async def respond(self, prompt, **kw):
            return "Merged.\n" + ASK

    class S:
        agent = Agent()
        _drone_on_outcome = staticmethod(lambda o: order.append(("outcome", o.get("awaiting_user"))))

        async def _deliver(self, response, **kw):
            order.append(("deliver", response))

    assert run(Scheduler._send_agent_message(S(), "Review job z", "drone")) is True
    assert order == [("outcome", "the word Release"), ("deliver", "Merged.")]


def _bell(data, jid, outcome, ok=True):
    assignments.open(jid, "chan-a")
    assignments.advance(jid, "result_ready")
    _marker(data, jid)
    seen = {}

    class S:
        async def _send_agent_message(self, prompt, channel_id):
            cb = getattr(self, "_drone_on_outcome", None)
            seen["had_cb"] = callable(cb)
            if cb and outcome is not None:
                cb(outcome)
            seen["at_delivery"] = _phase(jid)
            return ok

    s = S()
    run(Scheduler._drone_bell_loop(s, first_delay=0, interval=0, max_ticks=1))
    seen["cb_left"] = getattr(s, "_drone_on_outcome", None)
    return seen


def test_bell_completed_before_delivery(setup):
    data, _ = setup()
    seen = _bell(data, "aa0001", {"state": "completed", "evidence": "e"})
    assert seen["had_cb"] is True
    assert seen["at_delivery"] == "completed"
    assert _phase("aa0001") == "completed"
    assert seen["cb_left"] is None


def test_bell_awaiting_user_becomes_waiting_user_and_stays(setup):
    data, _ = setup()
    seen = _bell(data, "aa0002", {"state": "completed", "evidence": "e",
                                  "awaiting_user": "Release"})
    assert seen["at_delivery"] == "waiting_user"
    assert _phase("aa0002") == "waiting_user"
    assert assignments.next_action()["state"] == "waiting_user"


@pytest.mark.parametrize("state", ["blocked", "needs_attention"])
def test_bell_blocked_or_needs_attention_is_waiting_user(setup, state):
    data, _ = setup()
    _bell(data, "aa0003", {"state": state, "reason": "r"})
    assert _phase("aa0003") == "waiting_user"


def test_bell_without_outcome_still_completes(setup):
    data, _ = setup()
    _bell(data, "aa0004", None)
    assert _phase("aa0004") == "completed"


def test_bell_failed_send_restores_result_ready(setup):
    data, _ = setup()
    _bell(data, "aa0005", {"state": "completed", "evidence": "e"}, ok=False)
    assert _phase("aa0005") == "result_ready"


# ── S5 ──────────────────────────────────────────────────────────────────────

def test_answer_waiting_settles_only_waiting(setup):
    setup()
    assignments.open("bb0001", "c"); assignments.advance("bb0001", "waiting_user")
    assignments.open("bb0002", "c")  # running
    assert assignments.answer_waiting() == 1
    assert _phase("bb0001") == "completed"
    assert _phase("bb0002") == "running"


def test_answer_waiting_unconfigured_is_zero():
    assignments.configure(None)
    assert assignments.answer_waiting() == 0


def _agent(monkeypatch, calls):
    from harness.agent import GaladrielAgent
    a = GaladrielAgent.__new__(GaladrielAgent)
    a.last_media = {}
    a._running_turns = set()
    a._halted_turns = set()
    a._turn_plans = {}
    monkeypatch.setattr(GaladrielAgent, "_maybe_rollover", lambda self, ch: None)

    async def inner(self, *a, **k):
        return "ok"
    monkeypatch.setattr(GaladrielAgent, "_respond_inner", inner)
    monkeypatch.setattr(assignments, "answer_waiting", lambda: calls.append(1) or 0)
    return a


def test_user_turn_answers_waiting(monkeypatch):
    calls = []
    a = _agent(monkeypatch, calls)
    assert run(a.respond("hi", channel_id="c", origin="user")) == "ok"
    assert calls == [1]


def test_system_turn_does_not_answer_waiting(monkeypatch):
    calls = []
    a = _agent(monkeypatch, calls)
    run(a.respond("[SYSTEM:X]", channel_id="c", origin="system"))
    assert calls == []


def test_answer_waiting_failure_never_blocks_the_turn(monkeypatch):
    calls = []
    a = _agent(monkeypatch, calls)

    def boom():
        raise RuntimeError("x")
    monkeypatch.setattr(assignments, "answer_waiting", boom)
    assert run(a.respond("hi", channel_id="c", origin="user")) == "ok"
