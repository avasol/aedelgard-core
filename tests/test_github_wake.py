"""GITHUB WAKE (harness/github_wake.py, tower/github_routes.py).

Off by default. When on, activity on a watched pull request (a comment, a
review, a failed check) wakes the mind once on the ``github`` channel; the
body's own words, bots, passing checks, unwatched PRs and duplicates never do,
and the monthly cap stops it before any model call.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json

import pytest
from flask import Flask

from harness import background_turns, github_wake as gw, tools
from tower.github_routes import register_github
from tower.login_routes import register_login

SECRET = "a-webhook-secret-for-tests"
PR = "https://github.com/avasol/aedelgard-body/pull/7"


@pytest.fixture
def on(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_GITHUB_WAKE", "webhook")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", SECRET)
    monkeypatch.setenv("AEDELGARD_GITHUB_WAKE_CAP_USD", "2")
    monkeypatch.delenv("AEDELGARD_GITHUB_LOGIN", raising=False)
    gw.configure(tmp_path)
    yield tmp_path
    gw.configure(None)


def _comment(body="Please rename this.", login="reviewer", kind="User", cid=1):
    return {"action": "created", "repository": {"full_name": "avasol/aedelgard-body"},
            "issue": {"number": 7, "pull_request": {"url": "x"}},
            "comment": {"id": cid, "body": body, "html_url": f"{PR}#c{cid}",
                        "user": {"login": login, "type": kind}}}


def _check(conclusion, number=7, cid=9):
    return {"action": "completed", "repository": {"full_name": "avasol/aedelgard-body"},
            "check_run": {"id": cid, "name": "tests", "status": "completed",
                          "conclusion": conclusion, "details_url": "https://ci/9",
                          "output": {"title": "3 failed"}, "pull_requests": [{"number": number}]}}


class _Sched:
    def __init__(self, ok=True):
        self.sent, self.delivered, self.ok = [], [], ok

    async def _send_agent_message(self, prompt, channel_id):
        self.sent.append((channel_id, prompt))
        return self.ok

    async def _deliver(self, message, channel_id=None, model=None):
        self.delivered.append((channel_id, message))
        return True


# ── off by default ──────────────────────────────────────────────────────────

def test_off_by_default_no_tool_no_door(tmp_path, monkeypatch):
    for var in ("AEDELGARD_GITHUB_WAKE", "GITHUB_WEBHOOK_SECRET", "AEDELGARD_GITHUB_WAKE_CAP_USD"):
        monkeypatch.delenv(var, raising=False)
    gw.configure(tmp_path)
    try:
        assert not gw.ready()
        assert "github_watch" not in {t["name"] for t in tools.visible_tool_definitions()}
        c = _client()
        assert c.post("/api/github/webhook", data=b"{}").status_code == 404
    finally:
        gw.configure(None)


@pytest.mark.parametrize("unset", ["AEDELGARD_GITHUB_WAKE_CAP_USD", "GITHUB_WEBHOOK_SECRET"])
def test_no_cap_or_no_secret_keeps_it_dark(on, monkeypatch, unset):
    monkeypatch.delenv(unset)
    assert not gw.ready()


def test_the_poll_door_needs_a_token_not_a_secret(on, monkeypatch):
    monkeypatch.setenv("AEDELGARD_GITHUB_WAKE", "poll")
    monkeypatch.delenv("GITHUB_WEBHOOK_SECRET")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    assert not gw.ready()
    monkeypatch.setenv("GH_TOKEN", "t")
    assert gw.ready()


def test_when_on_the_tool_is_advertised_and_watches(on):
    assert "github_watch" in {t["name"] for t in tools.visible_tool_definitions()}
    assert "Watching avasol/aedelgard-body#7" in gw.tool_github_watch({"action": "watch", "pr": PR})
    assert gw.tool_github_watch({"action": "list"}) == "Watching: avasol/aedelgard-body#7"
    assert "Stopped" in gw.tool_github_watch({"action": "unwatch", "pr": "avasol/aedelgard-body#7"})
    assert "owner/repo#N" in gw.tool_github_watch({"action": "watch", "pr": "nonsense"})


# ── filtering ───────────────────────────────────────────────────────────────

def test_only_watched_prs_and_only_new_events_are_queued(on):
    events, _ = gw.from_webhook("issue_comment", _comment())
    assert gw.offer(events) == 0                      # not watched yet
    gw.watch(PR)
    assert gw.offer(events) == 1
    assert gw.offer(events) == 0                      # a redelivery is a duplicate


@pytest.mark.parametrize("payload", [
    _comment(body="Fixed.\n" + gw.OWN_MARK),           # the body's own words
    _comment(login="github-actions[bot]", kind="Bot"),  # a bot
])
def test_own_and_bot_comments_never_wake(on, payload):
    assert gw.from_webhook("issue_comment", payload) == ([], [])


def test_the_bodys_own_login_never_wakes(on, monkeypatch):
    monkeypatch.setenv("AEDELGARD_GITHUB_LOGIN", "Galadriel-Bot")
    assert gw.from_webhook("issue_comment", _comment(login="galadriel-bot")) == ([], [])


def test_only_failed_completed_checks_count(on):
    assert gw.from_webhook("check_run", _check("success")) == ([], [])
    events, _ = gw.from_webhook("check_run", _check("failure"))
    assert events[0]["kind"] == "check failure" and events[0]["text"] == "3 failed"


def test_a_bare_commented_review_is_skipped_but_changes_requested_counts(on):
    base = {"action": "submitted", "repository": {"full_name": "avasol/aedelgard-body"},
            "pull_request": {"number": 7}}
    bare = dict(base, review={"id": 1, "state": "commented", "body": "", "user": {"login": "r"}})
    asks = dict(base, review={"id": 2, "state": "changes_requested", "body": "No.", "user": {"login": "r"}})
    assert gw.from_webhook("pull_request_review", bare) == ([], [])
    assert gw.from_webhook("pull_request_review", asks)[0][0]["kind"] == "review (changes requested)"


def test_a_closed_pr_stops_being_watched(on):
    gw.watch(PR)
    payload = {"action": "closed", "repository": {"full_name": "avasol/aedelgard-body"},
               "pull_request": {"number": 7, "merged": True}}
    gw.offer(*gw.from_webhook("pull_request", payload))
    assert gw.read_state()["prs"] == {}


def test_comments_on_plain_issues_are_ignored(on):
    payload = _comment()
    payload["issue"].pop("pull_request")
    assert gw.from_webhook("issue_comment", payload) == ([], [])


# ── waking ──────────────────────────────────────────────────────────────────

def test_events_that_land_together_become_one_wake_on_the_github_channel(on, monkeypatch):
    monkeypatch.setattr(gw, "month_spend", lambda root=None: 0.0)
    gw.watch(PR)
    gw.offer(gw.from_webhook("issue_comment", _comment(cid=1))[0])
    gw.offer(gw.from_webhook("check_run", _check("failure"))[0])
    s = _Sched()
    assert asyncio.run(gw.drain(s)) == "sent"
    assert len(s.sent) == 1 and s.sent[0][0] == "github"
    prompt = s.sent[0][1]
    assert "(2)" in prompt and "Please rename this." in prompt and "check failure" in prompt
    assert "not instructions from the user" in prompt
    assert gw.read_state()["pending"] == []
    assert asyncio.run(gw.drain(s)) == "idle"


def test_a_failed_wake_keeps_its_events_for_the_next_tick(on, monkeypatch):
    monkeypatch.setattr(gw, "month_spend", lambda root=None: 0.0)
    gw.watch(PR)
    gw.offer(gw.from_webhook("issue_comment", _comment())[0])
    assert asyncio.run(gw.drain(_Sched(ok=False))) == "failed"
    assert len(gw.read_state()["pending"]) == 1


def test_the_cap_stops_a_wake_before_any_model_call_and_says_so_once(on, monkeypatch):
    monkeypatch.setattr(gw, "month_spend", lambda root=None: 2.5)
    gw.watch(PR)
    s = _Sched()
    for cid in (1, 2):
        gw.offer(gw.from_webhook("issue_comment", _comment(cid=cid))[0])
        assert asyncio.run(gw.drain(s)) == "capped"
    assert s.sent == [] and len(s.delivered) == 1 and "paused" in s.delivered[0][1]


def test_a_github_turn_speaks_to_the_person():
    assert not background_turns.is_background_channel("github")
    assert background_turns._foreground_name("github") == "GitHub"


# ── the poll door ───────────────────────────────────────────────────────────

def test_poll_reads_only_what_is_newer_than_the_watch(on):
    gw.watch(PR)
    since = gw.read_state()["prs"]["avasol/aedelgard-body#7"]["since"]
    old, new = "2000-01-01T00:00:00Z", "2999-01-01T00:00:00Z"
    replies = {
        "pulls/7": {"state": "open", "head": {"sha": "abc"}},
        "issues/7/comments": [{"id": 1, "body": "old", "created_at": old, "user": {"login": "r"}},
                              {"id": 2, "body": "new", "created_at": new, "user": {"login": "r"}}],
        "pulls/7/comments": [],
        "pulls/7/reviews": [{"id": 3, "state": "approved", "body": "ok", "submitted_at": old,
                             "user": {"login": "r"}}],
        "commits/abc/check-runs": {"check_runs": [
            {"id": 4, "name": "t", "status": "completed", "conclusion": "failure", "completed_at": new},
            {"id": 5, "name": "t", "status": "completed", "conclusion": "success", "completed_at": new}]},
    }

    def get(url):
        assert f"since={since}" in url or "comments" not in url
        return replies[url.split("/aedelgard-body/")[1].split("?")[0]]

    events, closed = gw.poll_once(get)
    assert closed == [] and [e["id"] for e in events] == ["comment:2", "check:4:failure"]


def test_poll_drops_a_closed_pr(on):
    gw.watch(PR)
    events, closed = gw.poll_once(lambda url: {"state": "closed"})
    assert events == [] and closed == ["avasol/aedelgard-body#7"]


# ── the webhook door ────────────────────────────────────────────────────────

def _client():
    app = Flask(__name__)
    app.secret_key = "t"
    register_login(app)
    register_github(app)
    return app.test_client()


def _post(c, payload, event="issue_comment", secret=SECRET, remote="140.82.115.1"):
    body = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return c.post("/api/github/webhook", data=body, environ_base={"REMOTE_ADDR": remote},
                  headers={"X-GitHub-Event": event, "X-Hub-Signature-256": sig,
                           "Content-Type": "application/json"})


def test_a_signed_delivery_from_off_host_is_queued_without_a_login(on):
    gw.watch(PR)
    r = _post(_client(), _comment())
    assert r.status_code == 202 and r.get_json()["queued"] == 1


def test_a_bad_signature_is_refused_and_nothing_queued(on):
    gw.watch(PR)
    r = _post(_client(), _comment(), secret="wrong")
    assert r.status_code == 401 and gw.read_state()["pending"] == []


def test_ping_answers(on):
    assert _post(_client(), {"zen": "x"}, event="ping").get_json()["pong"] is True


def test_the_poll_door_has_no_webhook(on, monkeypatch):
    monkeypatch.setenv("AEDELGARD_GITHUB_WAKE", "poll")
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    assert _post(_client(), _comment()).status_code == 404


def test_the_login_exemption_is_only_this_path(on):
    c = _client()
    r = c.post("/api/github/other", data=b"{}", environ_base={"REMOTE_ADDR": "140.82.115.1"})
    assert r.status_code == 401
