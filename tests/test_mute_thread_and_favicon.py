"""No mute threads: a drone review that cannot run is surfaced, not swallowed.

Pins (docs: this file is the spec):
  * a depleted prepaid balance (Gemini HTTP 402 "prepayment credits are
    depleted") classifies as quota exhaustion, like Anthropic's "credit balance
    is too low";
  * completion_handoff.review(refund=pred): when the brain call raises an error
    the predicate matches, the attempt is refunded (no output was produced),
    the state stays pending and the error is recorded as last_error, so an
    outage is never relabelled "no valid completion after three attempts";
    without refund, a raising call still burns its attempt (crash-loop guard);
  * Scheduler._send_agent_message records the failure text and, on the drone
    channel, reviews with refund=_is_quota_exhausted;
  * the drone bell tells the person, once per failure episode, that a review
    is stalled and why, via Scheduler._notice_review_stalled;
  * every Tower page carries the Aedelgard favicon; /favicon.ico serves it.
"""
import asyncio
import json
import re
from pathlib import Path

import pytest

from harness import scheduler as sched
from harness.scheduler import Scheduler
from tests.test_drone_bell import _markers, _write_marker
from tests.test_drone_service import setup  # noqa: F401  (fixture re-used)

ROOT = Path(__file__).resolve().parents[1]
GEMINI_402 = ('Gemini HTTP 402: {\n  "error": {\n    "code": 402,\n    "message": '
              '"Your prepayment credits are depleted. Please go to AI Studio"\n  }\n}')
ANTHROPIC_400 = ("Error code: 400 - {'type': 'error', 'error': {'type': "
                 "'invalid_request_error', 'message': 'Your credit balance is too low "
                 "to access the Anthropic API.'}}")


# ── classification ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("text", [GEMINI_402, ANTHROPIC_400])
def test_depleted_credit_is_quota(text):
    assert sched._is_quota_exhausted(RuntimeError(text)) is True


def test_rate_limit_still_not_quota():
    assert sched._is_quota_exhausted("Gemini HTTP 429: rate limit exceeded") is False


# ── review(): refund on an unreachable brain ─────────────────────────────────

def _state(tmp_path):
    return json.loads(next((Path(tmp_path) / 'reviews').glob('*.json')).read_text())


def test_review_refunds_attempt_when_brain_unreachable(tmp_path):
    from harness.completion_handoff import review

    async def dead(prompt):
        raise RuntimeError(ANTHROPIC_400)

    for _ in range(4):
        with pytest.raises(RuntimeError):
            asyncio.run(review('task', dead, tmp_path, refund=sched._is_quota_exhausted))
    st = _state(tmp_path)
    assert st['state'] == 'pending'
    assert st['attempts'] == 0
    assert 'credit balance is too low' in st.get('last_error', '')

    async def finish(prompt):
        return 'Done.\n<task_outcome>{"state":"completed","evidence":"tests green"}</task_outcome>'

    out = asyncio.run(review('task', finish, tmp_path, refund=sched._is_quota_exhausted))
    st = _state(tmp_path)
    assert st['state'] == 'completed' and st['attempts'] == 1
    assert 'needs attention' not in out.lower()


def test_review_without_refund_match_still_burns(tmp_path):
    from harness.completion_handoff import review

    async def boom(prompt):
        raise RuntimeError('transport')

    with pytest.raises(RuntimeError):
        asyncio.run(review('task', boom, tmp_path, refund=sched._is_quota_exhausted))
    assert _state(tmp_path)['attempts'] == 1


# ── _send_agent_message: the drone channel refunds; failures keep their words ─

def _fake(respond):
    delivered = []

    class S:
        agent = type('A', (), {'respond': staticmethod(respond)})()

        async def _deliver(self, message, channel_id=None, **kw):
            delivered.append(message)

    s = S()
    s.delivered = delivered
    return s


def test_drone_review_outage_never_becomes_needs_attention(tmp_path, monkeypatch):
    from harness import drone_service
    monkeypatch.setattr(drone_service, 'done_dir', lambda: str(tmp_path / 'done'))
    replies = [RuntimeError(GEMINI_402)] * 4 + [
        'Reviewed.\n<task_outcome>{"state":"completed","evidence":"diff read"}</task_outcome>']

    async def respond(prompt, **kw):
        r = replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    s = _fake(respond)
    for _ in range(4):
        assert asyncio.run(Scheduler._send_agent_message(s, 'Review job abc', 'drone')) is False
        assert s._last_send_error_kind == 'quota'
        assert 'prepayment credits are depleted' in s._last_send_error_text
    assert asyncio.run(Scheduler._send_agent_message(s, 'Review job abc', 'drone')) is True
    assert len(s.delivered) == 1
    assert 'needs attention' not in s.delivered[0].lower()


def test_failure_text_is_recorded_and_bounded():
    async def respond(prompt, **kw):
        raise RuntimeError('x' * 5000)

    s = _fake(respond)
    assert asyncio.run(Scheduler._send_agent_message(s, 'hi', 'heartbeat')) is False
    assert 0 < len(s._last_send_error_text) <= 500


# ── the bell surfaces a stalled review, once per episode ─────────────────────

@pytest.fixture
def sleeps(monkeypatch):
    recorded = []

    async def fake_sleep(delay, *a, **k):
        recorded.append(delay)

    monkeypatch.setattr(sched.asyncio, "sleep", fake_sleep)
    return recorded


def test_bell_notices_stall_once_per_episode(setup, sleeps):
    data, _ = setup()
    _write_marker(data, "aaa111")
    results = [False, False, False, True]
    notices = []

    class S:
        _last_send_error_kind = None
        _last_send_error_text = None

        async def _send_agent_message(self, prompt, channel_id):
            ok = results.pop(0)
            self._last_send_error_kind = None if ok else "quota"
            self._last_send_error_text = None if ok else GEMINI_402
            return ok

        async def _notice_review_stalled(self, job_ids, kind, retry_in):
            notices.append((list(job_ids), kind, retry_in))

    asyncio.run(Scheduler._drone_bell_loop(S(), first_delay=0, interval=30, max_ticks=4,
                                           max_backoff=240, quota_pause=900))
    assert notices == [(["aaa111"], "quota", 900)]
    assert _markers(data) == []          # the fourth tick delivered


def test_notice_review_stalled_speaks_plain_truth():
    sent = []

    class S:
        _last_send_error_text = GEMINI_402

        async def _deliver(self, message, channel_id=None, model="unset"):
            sent.append((message, channel_id, model))

    asyncio.run(Scheduler._notice_review_stalled(S(), ["abc123", "def456"], "quota", 1800))
    assert len(sent) == 1
    msg, channel, model = sent[0]
    assert channel == "drone" and model is None          # body-authored, not a brain
    for needle in ("abc123", "def456", "out of credit", "30 min", "preserved",
                   "prepayment credits are depleted"):
        assert needle in msg, needle

    sent.clear()
    S._last_send_error_text = "openai HTTP 500: boom"
    asyncio.run(Scheduler._notice_review_stalled(S(), ["abc123"], "error", 120))
    msg = sent[0][0]
    assert "out of credit" not in msg and "could not run" in msg and "HTTP 500" in msg


# ── favicon ──────────────────────────────────────────────────────────────────

TEMPLATES = sorted(p for p in (ROOT / "tower" / "templates").glob("*.html")
                   if "<head>" in p.read_text(encoding="utf-8"))


@pytest.mark.parametrize("tpl", TEMPLATES, ids=lambda p: p.name)
def test_every_page_links_the_favicon(tpl):
    head = tpl.read_text(encoding="utf-8").split("</head>")[0]
    assert re.search(r'<link[^>]+rel="icon"[^>]+href="/static/logo-tile\.svg"', head) or \
        re.search(r'<link[^>]+href="/static/logo-tile\.svg"[^>]+rel="icon"', head)


def test_favicon_ico_route_serves_the_mark():
    from tower.app import create_tower
    client = create_tower(agent=None, scheduler=None).test_client()
    resp = client.get("/favicon.ico")
    assert resp.status_code == 200
    assert resp.mimetype == "image/svg+xml"
    assert b"<svg" in resp.get_data()[:400]


# ── an unreachable brain refunds too, not only an exhausted quota ─────────────

def _status_error(code):
    class StatusError(Exception):
        status_code = code
    return StatusError(f"HTTP {code}")


def _unreachable_errors():
    import httpx
    out = [httpx.ConnectError("connection refused"), httpx.ReadTimeout("read timed out"),
           _status_error(503), _status_error(529), _status_error(429)]
    try:
        import anthropic
        out.append(anthropic.APIConnectionError(request=httpx.Request("POST", "https://x")))
    except Exception:
        pass
    return out


@pytest.mark.parametrize("exc", _unreachable_errors(), ids=lambda e: type(e).__name__)
def test_drone_review_refunds_when_the_brain_cannot_be_reached(tmp_path, monkeypatch, exc):
    from harness import drone_service
    monkeypatch.setattr(drone_service, 'done_dir', lambda: str(tmp_path / 'done'))
    replies = [exc] * 4 + [
        'Reviewed.\n<task_outcome>{"state":"completed","evidence":"diff read"}</task_outcome>']

    async def respond(prompt, **kw):
        r = replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    s = _fake(respond)
    for _ in range(4):
        assert asyncio.run(Scheduler._send_agent_message(s, 'Review job abc', 'drone')) is False
    assert asyncio.run(Scheduler._send_agent_message(s, 'Review job abc', 'drone')) is True
    assert 'needs attention' not in s.delivered[-1].lower()


@pytest.mark.parametrize("exc", [ValueError("bad tool input"), _status_error(400)],
                         ids=["ValueError", "HTTP400"])
def test_a_brain_that_answers_with_an_error_still_burns_the_attempt(tmp_path, exc):
    from harness.completion_handoff import brain_unreachable
    assert not brain_unreachable(exc)
