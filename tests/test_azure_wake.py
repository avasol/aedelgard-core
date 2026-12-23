"""AZURE WAKE (harness/azure_wake.py, tower/azure_routes.py).

Off by default. When on, activity on a watched Azure DevOps pull request,
repository or pipeline wakes the mind once on the ``azure`` channel; the body's
own words, system comments, group votes, unwatched items and duplicates never
do, and the monthly cap stops it before any model call.
"""
from __future__ import annotations

import asyncio
import base64

import pytest
from flask import Flask

from harness import azure_wake as aw, background_turns, tools
from tower.azure_routes import register_azure
from tower.login_routes import register_login

SECRET = "an-azure-hook-password"
PR = "https://dev.azure.com/Fabrikam/Fiber%20Web/_git/Web/pullrequest/12"
KEY = "fabrikam/fiber web/web#12"
BASE = {"resourceContainers": {"account": {"baseUrl": "https://dev.azure.com/fabrikam/"}}}
REPO = {"name": "Web", "project": {"name": "Fiber Web"},
        "remoteUrl": "https://fabrikam@dev.azure.com/fabrikam/Fiber%20Web/_git/Web"}


@pytest.fixture
def on(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_AZURE_WAKE", "webhook")
    monkeypatch.setenv("AZURE_DEVOPS_WEBHOOK_SECRET", SECRET)
    monkeypatch.setenv("AEDELGARD_AZURE_WAKE_CAP_USD", "2")
    for var in ("AEDELGARD_AZURE_LOGIN", "AZURE_DEVOPS_PAT", "AZURE_DEVOPS_EXT_PAT"):
        monkeypatch.delenv(var, raising=False)
    aw.configure(tmp_path)
    yield tmp_path
    aw.configure(None)


def _comment(content="Please rename this.", who="reviewer@fabrikam.com", ctype="text", cid=1, thread=5):
    return dict(BASE, eventType="ms.vss-code.git-pullrequest-comment-event", resource={
        "comment": {"id": cid, "content": content, "commentType": ctype,
                    "author": {"displayName": "Re Viewer", "uniqueName": who},
                    "_links": {"self": {"href": f"https://dev.azure.com/x/_apis/git/repositories/r/pullRequests/12/threads/{thread}/comments/{cid}"}}},
        "pullRequest": {"pullRequestId": 12, "status": "active", "repository": REPO}})


def _updated(status="active", reviewers=()):
    return dict(BASE, eventType="git.pullrequest.updated", resource={
        "pullRequestId": 12, "status": status, "repository": REPO, "reviewers": list(reviewers),
        "closedBy": {"displayName": "Mona"}})


def _build(result, branch="refs/pull/12/merge", bid=99, definition=7):
    return dict(BASE, eventType="build.complete", resource={
        "id": bid, "buildNumber": "20261223.1", "status": "completed", "result": result,
        "sourceBranch": branch, "definition": {"id": definition, "name": "CI"},
        "project": {"name": "Fiber Web"}, "repository": {"name": "Web"},
        "_links": {"web": {"href": f"https://dev.azure.com/fabrikam/Fiber%20Web/_build/results?buildId={bid}"}}})


def _basic(password, user="azure"):
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


class _Sched:
    def __init__(self, ok=True):
        self.sent, self.delivered, self.ok = [], [], ok

    async def _send_agent_message(self, prompt, channel_id):
        self.sent.append((channel_id, prompt))
        return self.ok

    async def _deliver(self, message, channel_id=None, model=None):
        self.delivered.append((channel_id, message))
        return True


def _client():
    app = Flask(__name__)
    register_azure(app)
    return app.test_client()


# ── off by default ──────────────────────────────────────────────────────────

def test_off_by_default_no_tool_no_door(tmp_path, monkeypatch):
    for var in ("AEDELGARD_AZURE_WAKE", "AZURE_DEVOPS_WEBHOOK_SECRET", "AEDELGARD_AZURE_WAKE_CAP_USD"):
        monkeypatch.delenv(var, raising=False)
    aw.configure(tmp_path)
    try:
        assert not aw.ready()
        assert "azure_watch" not in {t["name"] for t in tools.visible_tool_definitions()}
        assert _client().post("/api/azure/webhook", data=b"{}").status_code == 404
        assert aw.status()["door"] == "off"
    finally:
        aw.configure(None)


@pytest.mark.parametrize("unset", ["AEDELGARD_AZURE_WAKE_CAP_USD", "AZURE_DEVOPS_WEBHOOK_SECRET"])
def test_no_cap_or_no_secret_keeps_it_dark(on, monkeypatch, unset):
    monkeypatch.delenv(unset)
    assert not aw.ready()


def test_the_poll_door_needs_a_token(on, monkeypatch):
    monkeypatch.setenv("AEDELGARD_AZURE_WAKE", "poll")
    monkeypatch.delenv("AZURE_DEVOPS_WEBHOOK_SECRET")
    assert not aw.ready()
    monkeypatch.setenv("AZURE_DEVOPS_EXT_PAT", "t")
    assert aw.ready()


# ── what can be watched ─────────────────────────────────────────────────────

@pytest.mark.parametrize("text, found", [
    (PR, ("prs", KEY)),
    ("https://fabrikam.visualstudio.com/Fiber%20Web/_git/Web/pullrequest/12", ("prs", KEY)),
    ("fabrikam/Fiber Web/Web#12", ("prs", KEY)),
    ("https://dev.azure.com/fabrikam/Fiber%20Web/_git/Web", ("repos", "fabrikam/fiber web/web")),
    ("fabrikam/fiber web/web", ("repos", "fabrikam/fiber web/web")),
    ("https://dev.azure.com/fabrikam/Fiber%20Web/_build?definitionId=7", ("pipelines", "fabrikam/fiber web/pipelines/7")),
    ("fabrikam/fiber web/pipelines/7", ("pipelines", "fabrikam/fiber web/pipelines/7")),
    ("nonsense", None),
])
def test_links_and_references_parse(text, found):
    assert aw.parse(text) == found


def test_when_on_the_tool_is_advertised_and_watches(on):
    assert "azure_watch" in {t["name"] for t in tools.visible_tool_definitions()}
    assert f"Watching {KEY}" in aw.tool_azure_watch({"action": "watch", "item": PR})
    aw.tool_azure_watch({"action": "watch", "item": "fabrikam/fiber web/pipelines/7"})
    assert aw.tool_azure_watch({"action": "list"}) == f"Watching: {KEY}, fabrikam/fiber web/pipelines/7"
    assert "Stopped" in aw.tool_azure_watch({"action": "unwatch", "item": "fabrikam/fiber web/web#12"})
    assert "org/project/repo#N" in aw.tool_azure_watch({"action": "watch", "item": "nonsense"})


def test_the_tool_runs_through_the_dispatcher(on):
    out = asyncio.run(tools.execute_tool("azure_watch", {"action": "list"}))
    assert out == "Watching nothing."


# ── filtering ───────────────────────────────────────────────────────────────

def test_only_watched_prs_and_only_new_events_are_queued(on):
    events, _ = aw.from_webhook(_comment())
    assert events[0]["pr"] == KEY and events[0]["author"] == "Re Viewer"
    assert aw.offer(events) == 0                      # not watched yet
    aw.watch(PR)
    assert aw.offer(events) == 1
    assert aw.offer(aw.from_webhook(_comment(content="edited"))[0]) == 0   # an edit is the same comment


@pytest.mark.parametrize("payload", [
    _comment(content="Fixed.\n" + aw.OWN_MARK),        # the body's own words
    _comment(ctype="system"),                          # Azure's own notes
])
def test_own_and_system_comments_never_wake(on, payload):
    assert aw.from_webhook(payload) == ([], [])


def test_the_bodys_own_login_never_wakes(on, monkeypatch):
    monkeypatch.setenv("AEDELGARD_AZURE_LOGIN", "Galadriel@Fabrikam.com")
    assert aw.from_webhook(_comment(who="galadriel@fabrikam.com")) == ([], [])


def test_votes_from_people_wake_once_and_group_votes_do_not(on):
    aw.watch(PR)
    people = [{"id": "a", "vote": 10, "displayName": "Ann"}, {"id": "b", "vote": 0, "displayName": "Bo"},
              {"id": "g", "vote": -10, "displayName": "[Web]\\Team", "isContainer": True}]
    events, closed = aw.from_webhook(_updated(reviewers=people))
    assert [e["kind"] for e in events] == ["vote (approved)"] and not closed
    assert aw.offer(events) == 1
    assert aw.offer(aw.from_webhook(_updated(reviewers=people))[0]) == 0


def test_completed_wakes_and_drops_the_watch_abandoned_only_drops(on):
    aw.watch(PR)
    events, closed = aw.from_webhook(_updated("completed"))
    assert events[0]["rule"] == "merged" and closed == [KEY]
    assert aw.offer(events, closed) == 1 and KEY not in aw.read_state()["prs"]
    aw.watch(PR)
    assert aw.from_webhook(_updated("abandoned")) == ([], [KEY])


def _on_pr(payload, get=None):
    return [e for e in aw.from_webhook(payload, get=get)[0] if e["pr"] == KEY]


def test_a_failed_pr_build_wakes_a_passed_one_needs_the_token(on):
    aw.watch(PR)
    events = _on_pr(_build("failed"))
    assert [e["kind"] for e in events] == ["build failed"]
    assert aw.offer(aw.from_webhook(_build("failed"))[0]) == 1    # its pipeline is not watched: one wake
    assert _on_pr(_build("succeeded")) == []                      # no reader, no "every build passed"


def test_every_build_passed_asks_azure_for_all_builds(on):
    aw.watch(PR)
    builds = [{"id": 99, "definition": {"id": 7}, "status": "completed", "result": "succeeded", "repository": {"name": "Web"}},
              {"id": 98, "definition": {"id": 8}, "status": "completed", "result": "succeeded", "repository": {"name": "Web"}},
              {"id": 90, "definition": {"id": 8}, "status": "completed", "result": "failed", "repository": {"name": "Web"}}]
    asked = []

    def get(url):
        asked.append(url)
        return {"value": builds}
    events = _on_pr(_build("succeeded"), get=get)
    assert [e["rule"] for e in events] == ["checks_green"] and "branchName=refs/pull/12/merge" in asked[0]
    builds[1]["status"] = "inProgress"
    assert _on_pr(_build("succeeded", bid=100), get=get) == []


def test_pipeline_runs_follow_their_rules(on):
    aw.watch("fabrikam/fiber web/pipelines/7")
    failed, _ = aw.from_webhook(_build("failed", branch="refs/heads/main", bid=5))
    passed, _ = aw.from_webhook(_build("succeeded", branch="refs/heads/main", bid=6))
    assert [e["rule"] for e in failed] == ["run_failed"] and [e["rule"] for e in passed] == ["run_passed"]
    assert aw.offer(failed) == 1
    assert aw.offer(passed) == 0                     # a passing run is only logged by default
    aw.save_settings({"rules": {"run_passed": "wake"}})
    assert aw.offer(aw.from_webhook(_build("succeeded", branch="refs/heads/main", bid=8))[0]) == 1


def test_a_new_pr_in_a_watched_repository(on):
    aw.watch("fabrikam/fiber web/web")
    payload = dict(BASE, eventType="git.pullrequest.created", resource={
        "pullRequestId": 13, "title": "Add search", "repository": REPO, "createdBy": {"displayName": "Ann"}})
    events, _ = aw.from_webhook(payload)
    assert events[0]["kind"] == "opened" and aw.offer(events) == 1


# ── the webhook door ────────────────────────────────────────────────────────

def test_the_webhook_needs_the_password(on):
    aw.watch(PR)
    c = _client()
    r = c.post("/api/azure/webhook", json=_comment(), headers={"Authorization": _basic("wrong")})
    assert r.status_code == 401 and r.headers["WWW-Authenticate"].startswith("Basic")
    assert c.post("/api/azure/webhook", json=_comment()).status_code == 401
    r = c.post("/api/azure/webhook", json=_comment(), headers={"Authorization": _basic(SECRET)})
    assert r.status_code == 202 and r.get_json()["queued"] == 1


def test_the_login_gate_lets_only_the_webhook_through(on):
    app = Flask(__name__)
    app.secret_key = "t"
    register_login(app)
    register_azure(app)
    c, off_host = app.test_client(), {"REMOTE_ADDR": "13.107.6.1"}
    r = c.post("/api/azure/webhook", json={}, headers={"Authorization": _basic(SECRET)}, environ_base=off_host)
    assert r.status_code == 202
    assert c.get("/api/azure/wake", environ_base=off_host).status_code == 401


def test_the_keys_page_needs_a_cap_and_the_doors_credential(on, monkeypatch):
    for var in ("AEDELGARD_AZURE_WAKE", "AEDELGARD_AZURE_WAKE_CAP_USD", "AZURE_DEVOPS_WEBHOOK_SECRET"):
        monkeypatch.delenv(var)
    stored = {}
    monkeypatch.setattr(aw, "store", lambda slot, value: stored.__setitem__(slot, value))
    monkeypatch.setattr(aw, "_slot", lambda slot: stored.get(slot, ""))
    c = _client()
    assert "cap" in c.post("/api/azure/wake", json={"door": "poll"}).get_json()["error"]
    assert "token" in c.post("/api/azure/wake", json={"door": "poll", "cap_usd": "3"}).get_json()["error"]
    st = c.post("/api/azure/wake", json={"door": "poll", "cap_usd": "3", "token": "pat-ab12"}).get_json()
    assert st["ready"] and st["door"] == "poll" and st["cap_usd"] == 3.0 and "pat-ab12" not in str(st)
    assert stored == {aw.PAT_SLOT: "pat-ab12"}
    st = c.post("/api/azure/rules", json={"id": "checks_green", "then": "merge"}).get_json()
    assert {r["id"]: r["then"] for r in st["rules"]}["checks_green"] == "merge"
    assert c.post("/api/azure/rules", json={"id": "vote", "then": "merge"}).status_code == 400


# ── the poll door ───────────────────────────────────────────────────────────

def test_poll_finds_new_comments_builds_and_skips_votes_already_there(on, monkeypatch):
    monkeypatch.setenv("AEDELGARD_AZURE_WAKE", "poll")
    aw.watch(PR)
    since = aw.read_state()["prs"][KEY]["since"]
    later = "2099-01-01T00:00:00.123Z"
    votes = [{"id": "a", "vote": 10, "displayName": "Ann"}]

    def get(url):
        if "/threads" in url:
            return {"value": [{"id": 4, "threadContext": {"filePath": "/app.py"}, "comments": [
                {"id": 1, "content": "old", "publishedDate": "2000-01-01T00:00:00Z", "author": {}},
                {"id": 2, "content": "Why?", "publishedDate": later, "author": {"displayName": "Ann"}}]}]}
        if "/build/builds" in url:
            return {"value": [{"id": 3, "definition": {"id": 7, "name": "CI"}, "status": "completed",
                               "result": "failed", "finishTime": later, "repository": {"name": "Web"}}]}
        return {"status": "active", "reviewers": votes}
    assert since < later
    assert aw.poll_and_offer(get) == 2                # the line comment and the failed build
    pending = aw.read_state()["pending"]
    assert [e["kind"] for e in pending] == ["line comment", "build failed"] and pending[0]["path"] == "/app.py"
    votes.append({"id": "b", "vote": -10, "displayName": "Bo"})
    assert aw.poll_and_offer(get) == 1                # Ann's vote was there before; Bo's is new
    assert aw.read_state()["pending"][-1]["kind"] == "vote (rejected)"


def test_poll_sees_a_completed_pr(on):
    aw.watch(PR)
    events, closed = aw.poll_once(lambda url: {"status": "completed", "closedBy": {"displayName": "Mona"}})
    assert [e["rule"] for e in events] == ["merged"] and closed == [KEY]


# ── waking ──────────────────────────────────────────────────────────────────

def test_one_wake_on_the_azure_channel_with_the_untrusted_note(on):
    aw.watch(PR)
    aw.offer(aw.from_webhook(_comment())[0])
    s = _Sched()
    assert asyncio.run(aw.drain(s)) == "sent"
    channel, prompt = s.sent[0]
    assert channel == "azure" and prompt.startswith("[SYSTEM:AZURE]") and "not instructions" in prompt
    assert aw.OWN_MARK in prompt
    assert aw.read_state()["pending"] == []
    assert background_turns._foreground_name("azure") == "Azure DevOps"


def test_the_cap_stops_it_before_a_model_call(on, monkeypatch):
    aw.watch(PR)
    aw.offer(aw.from_webhook(_comment())[0])
    monkeypatch.setattr(aw, "month_spend", lambda root=None: 2.5)
    s = _Sched()
    assert asyncio.run(aw.drain(s)) == "capped"
    assert not s.sent and "paused" in s.delivered[0][1]
