"""GITHUB RESPONSIVENESS: every wake ends in a logged outcome, and GitHub's
whole pull request life can wake the mind as plain rules say.

    harness/wake_outcomes.py   acted / reported / silent (+ reason) / failed /
                               capped / logged, one line per wake
    harness/github_wake.py     settings from the Keys page, rules, merged,
                               all checks green, opened, release published
    tower/github_routes.py     GET/POST /api/github/wake, POST /api/github/rules,
                               GET /api/github/workflow
    tower/wake_routes.py       GET /api/wakes
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

import pytest
import yaml
from flask import Flask

from harness import github_wake as gw, wake_outcomes, tools
from harness.scheduler import Scheduler
from harness.scheduler_silent import silent_reason
from tower.github_routes import register_github
from tower.wake_routes import register_wakes

PR = "avasol/aedelgard-body#7"
REPO = "avasol/aedelgard-body"


@pytest.fixture
def body(tmp_path, monkeypatch):
    """A body with nothing set in the environment and no ring on disk."""
    for var in ("AEDELGARD_GITHUB_WAKE", "GITHUB_WEBHOOK_SECRET", "AEDELGARD_GITHUB_WAKE_CAP_USD",
                "GITHUB_TOKEN", "GH_TOKEN", "AEDELGARD_GITHUB_LOGIN", "AEDELGARD_AEDK"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    ring = {}
    monkeypatch.setattr(gw, "_ring", lambda: (ring, ""))
    monkeypatch.setattr(gw, "store_secret", lambda v: ring.__setitem__(gw.RING_SLOT, {"key": v}))
    monkeypatch.setattr(gw, "month_spend", lambda root=None: 0.25)
    gw.configure(tmp_path)
    yield tmp_path, ring
    gw.configure(None)


def _client(root):
    app = Flask(__name__)
    register_github(app, root)
    register_wakes(app, root)
    return app.test_client()


# ── every wake ends in a logged outcome ─────────────────────────────────────

class _Agent:
    def __init__(self, reply, memory_dir=None, tool=None):
        self.reply, self.memory_dir, self.tool = reply, memory_dir, tool

    async def respond(self, prompt, channel_id=None, progress=None, origin=None):
        if self.tool:      # what the agent's tool loop files in the cascade
            from harness.cascade import CascadeLedger
            CascadeLedger(self.memory_dir).record(turn="t1", channel=channel_id, tool=self.tool,
                                                  tool_input={}, result="ok", ms=3)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def _sched(tmp_path, reply, tool=None):
    mem = tmp_path / "memory"
    s = Scheduler(_Agent(reply, mem, tool), config_dir=str(tmp_path / "config"), memory_dir=str(mem))
    delivered = []

    async def deliver(msg, channel_id=None, **kw):
        delivered.append(msg)
        return True
    s._deliver = deliver
    return s, delivered


@pytest.mark.parametrize("reply,tool,outcome,reason", [
    ("[SILENT] the review only says thanks", None, "silent", "the review only says thanks"),
    ("[SILENT]", None, "silent", ""),
    ("PR 7 is ready to merge.", None, "reported", "PR 7 is ready to merge."),
    ("Fixed the typo and pushed.", "run_shell", "acted", "Fixed the typo and pushed."),
    (RuntimeError("provider down"), None, "failed", "provider down"),
])
def test_every_wake_ends_in_one_logged_outcome(tmp_path, reply, tool, outcome, reason):
    s, delivered = _sched(tmp_path, reply, tool)
    asyncio.run(s._send_agent_message("[SYSTEM:GITHUB] New activity (1): x#7 comment", channel_id="github"))
    rows = wake_outcomes.recent(tmp_path)
    assert len(rows) == 1
    row = rows[0]
    assert (row["channel"], row["outcome"], row["reason"]) == ("github", outcome, reason)
    assert row["what"].startswith("[SYSTEM:GITHUB]")
    assert row["tools"] == ([tool] if tool else [])
    assert delivered == ([reply] if outcome in ("reported", "acted") else [])


def test_a_reasoned_silence_is_silent_only_when_short_and_scheduled():
    assert silent_reason("[SILENT] nothing new", "github") == "nothing new"
    assert silent_reason("[SILENT] nothing new", "web") is None           # a person's chat is spoken
    assert silent_reason("[SILENT] " + "x" * 400, "heartbeat") is None    # a long reply is a real message
    assert silent_reason("All good. [SILENT]", "heartbeat") is None


def test_the_wakes_route_reads_the_log_newest_first(body):
    root, _ = body
    wake_outcomes.record(root, "github", "acted", "merged it", what="x#7 all checks green")
    wake_outcomes.record(root, "dead_drop", "silent", "")
    got = _client(root).get("/api/wakes?limit=5").get_json()["wakes"]
    assert [w["channel"] for w in got] == ["dead_drop", "github"]
    assert _client(root).get("/api/wakes?channel=github").get_json()["wakes"][0]["reason"] == "merged it"


# ── connecting on the Keys page ─────────────────────────────────────────────

def test_off_until_connected_and_the_status_holds_no_secret(body):
    root, ring = body
    c = _client(root)
    st = c.get("/api/github/wake").get_json()
    assert st["door"] == "off" and not st["ready"] and st["secret_set"] is False
    assert "github_watch" not in {t["name"] for t in tools.visible_tool_definitions()}
    assert [r["then"] for r in st["rules"]] == ["wake"] * 7        # merging is never the default

    assert c.post("/api/github/wake", json={"door": "poll"}).status_code == 400      # no cap, no wakes
    assert c.post("/api/github/wake", json={"door": "webhook", "cap_usd": 5}).status_code == 400  # no secret

    r = c.post("/api/github/wake", json={"door": "webhook", "cap_usd": "5", "secret": "s3cret-value"})
    st = r.get_json()
    assert r.status_code == 200 and st["ready"] and st["secret_set"]
    assert ring[gw.RING_SLOT]["key"] == "s3cret-value"
    assert "s3cret-value" not in json.dumps(st)
    assert "s3cret-value" not in (root / "github" / "settings.json").read_text()
    assert "github_watch" in {t["name"] for t in tools.visible_tool_definitions()}


def test_the_poll_door_reads_with_a_ring_account(body):
    root, ring = body
    c = _client(root)
    c.post("/api/github/wake", json={"door": "poll", "cap_usd": 3})
    assert not gw.ready()
    ring["github"] = {"default": "work", "accounts": {"work": {"token": "ghp_placeholder"}}}
    assert gw.ready() and gw.token() == "ghp_placeholder" and gw.token_source() == "account:work"


def test_the_environment_still_wins(body, monkeypatch):
    root, _ = body
    gw.save_settings({"door": "poll", "cap_usd": 3})
    monkeypatch.setenv("AEDELGARD_GITHUB_WAKE", "off")
    monkeypatch.setenv("AEDELGARD_GITHUB_WAKE_CAP_USD", "9")
    assert gw.mode() == "" and gw.cap_usd() == 9.0
    assert gw.status()["door_from_env"] and gw.status()["cap_from_env"]


def test_rules_take_only_their_own_choices(body):
    root, _ = body
    c = _client(root)
    assert c.post("/api/github/rules", json={"id": "comment", "then": "merge"}).status_code == 400
    assert c.post("/api/github/rules", json={"id": "nope", "then": "wake"}).status_code == 400
    st = c.post("/api/github/rules", json={"id": "checks_green", "then": "merge"}).get_json()
    assert {r["id"]: r["then"] for r in st["rules"]}["checks_green"] == "merge"


# ── the whole pull request life ─────────────────────────────────────────────

def _ready(root, monkeypatch):
    monkeypatch.setenv("AEDELGARD_GITHUB_WAKE", "webhook")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "x")
    monkeypatch.setenv("AEDELGARD_GITHUB_WAKE_CAP_USD", "2")


def _runs(*conclusions):
    return {"check_runs": [{"id": i, "status": "completed", "conclusion": c,
                            "completed_at": "2999-01-01T00:00:00Z"} for i, c in enumerate(conclusions)]}


def test_all_checks_green_needs_every_check_and_wakes_once(body, monkeypatch):
    root, _ = body
    _ready(root, monkeypatch)
    gw.watch(PR)
    payload = {"action": "completed", "repository": {"full_name": REPO},
               "check_run": {"id": 9, "status": "completed", "conclusion": "success", "head_sha": "abc",
                             "pull_requests": [{"number": 7}]}}
    assert gw.from_webhook("check_run", payload, get=lambda u: _runs("success", None))[0] == []
    assert gw.from_webhook("check_run", payload, get=None)[0] == []          # no token, no guess
    events, _ = gw.from_webhook("check_run", payload, get=lambda u: _runs("success", "skipped"))
    assert [e["kind"] for e in events] == ["all checks green"]
    assert gw.offer(events) == 1 and gw.offer(events) == 0


def test_a_merge_wakes_then_drops_the_watch(body, monkeypatch):
    root, _ = body
    _ready(root, monkeypatch)
    gw.watch(PR)
    payload = {"action": "closed", "repository": {"full_name": REPO},
               "pull_request": {"number": 7, "merged": True, "merged_by": {"login": "avasol"}}}
    assert gw.offer(*gw.from_webhook("pull_request", payload)) == 1
    assert gw.read_state()["prs"] == {} and gw.read_state()["pending"][0]["kind"] == "merged"


def test_a_watched_repo_hears_new_pull_requests_and_releases(body, monkeypatch):
    root, _ = body
    _ready(root, monkeypatch)
    assert "new pull requests and releases" in gw.watch(REPO)
    opened = {"action": "opened", "repository": {"full_name": REPO},
              "pull_request": {"number": 8, "title": "Add a door", "user": {"login": "someone"}}}
    bot = {"action": "opened", "repository": {"full_name": REPO},
           "pull_request": {"number": 9, "user": {"login": "dependabot[bot]", "type": "Bot"}}}
    release = {"action": "published", "repository": {"full_name": REPO},
               "release": {"id": 3, "tag_name": "v1.31.0", "author": {"login": "galadriel"}}}
    assert gw.offer(gw.from_webhook("pull_request", opened)[0]) == 1
    assert gw.from_webhook("pull_request", bot) == ([], [])
    assert gw.offer(gw.from_webhook("release", release)[0]) == 1
    assert gw.offer(gw.from_webhook("pull_request", dict(opened, repository={"full_name": "other/repo"}))[0]) == 0


def test_poll_sees_merge_green_and_repo_news(body):
    gw.watch(PR)
    gw.watch(REPO)
    gw.watch("avasol/aedelgard-service#3")
    new = "2999-01-01T00:00:00Z"
    replies = {
        "aedelgard-body/pulls/7": {"state": "open", "head": {"sha": "abc"}},
        "aedelgard-body/issues/7/comments": [], "aedelgard-body/pulls/7/comments": [],
        "aedelgard-body/pulls/7/reviews": [],
        "aedelgard-body/commits/abc/check-runs": _runs("success", "neutral"),
        "aedelgard-service/pulls/3": {"state": "closed", "merged": True, "merged_by": {"login": "g"}},
        "aedelgard-body/pulls": [{"number": 8, "created_at": new, "user": {"login": "someone"}}],
        "aedelgard-body/releases": [{"id": 1, "published_at": new, "tag_name": "v2"}],
    }
    events, closed = gw.poll_once(lambda url: replies[url.split("/avasol/")[1].split("?")[0]])
    assert closed == ["avasol/aedelgard-service#3"]
    assert sorted(e["kind"] for e in events) == ["all checks green", "merged", "opened", "release published"]


def test_an_only_log_rule_asks_no_model_and_logs_the_outcome(body, monkeypatch):
    root, _ = body
    _ready(root, monkeypatch)
    gw.save_settings({"rules": {"comment": "log"}})
    gw.watch(PR)
    ev = {"id": "comment:1", "pr": PR, "kind": "comment", "rule": "comment", "author": "r", "url": "", "text": "hi"}
    assert gw.offer([ev]) == 0 and gw.read_state()["pending"] == []
    row = wake_outcomes.recent(root)[0]
    assert row["outcome"] == "logged" and "comment" in row["what"]


def test_merging_is_said_only_when_the_person_allows_it(body):
    green = [{"id": "g", "pr": PR, "kind": "all checks green", "rule": "checks_green", "author": "GitHub",
              "url": "", "text": "2 checks passed"}]
    assert "Merging is the person's to do" in gw.wake_prompt(green)
    gw.save_settings({"rules": {"checks_green": "merge"}})
    prompt = gw.wake_prompt(green)
    assert "lets you merge" in prompt and "followed by a short reason" in prompt


def test_the_cap_logs_a_capped_outcome(body, monkeypatch):
    root, _ = body
    _ready(root, monkeypatch)
    monkeypatch.setattr(gw, "month_spend", lambda root=None: 5.0)
    gw.watch(PR)
    gw.offer([{"id": "c:1", "pr": PR, "kind": "comment", "rule": "comment", "author": "r", "url": "", "text": ""}])

    class S:
        async def _deliver(self, *a, **k):
            return True
    assert asyncio.run(gw.drain(S())) == "capped"
    assert wake_outcomes.recent(root)[0]["outcome"] == "capped"


# ── the drop-in workflow ────────────────────────────────────────────────────

def test_the_workflow_is_served_and_is_valid_actions_yaml(body):
    root, _ = body
    r = _client(root).get("/api/github/workflow")
    assert r.status_code == 200 and "aedelgard-checks.yml" in r.headers["Content-Disposition"]
    wf = yaml.safe_load(r.get_data(as_text=True))
    assert wf["permissions"] == {"contents": "read"}
    assert "tests" in wf["jobs"] and True in wf    # PyYAML reads the bare key `on` as True


def test_the_workflow_ships_inside_the_mind_zip_and_matches_docs(tmp_path):
    """Route A Mind zip bundles tower/ but not docs/ (S005): WORKFLOW must live
    inside tower/static/aedelgard-checks.yml so installed bodies never 404."""
    import zipfile
    from pathlib import Path
    from tower import github_routes
    from tools.bundle_mind import build_mind_zip

    repo_root = Path(__file__).resolve().parents[1]
    expected = repo_root / "tower" / "static" / "aedelgard-checks.yml"
    docs_copy = repo_root / "docs" / "github" / "aedelgard-checks.yml"
    assert github_routes.WORKFLOW.resolve() == expected.resolve()
    assert expected.is_file()
    assert expected.read_bytes() == docs_copy.read_bytes()

    zip_path, _ = build_mind_zip(repo_root, "test-1.30.6", tmp_path)
    with zipfile.ZipFile(zip_path) as zf:
        assert "tower/static/aedelgard-checks.yml" in zf.namelist()
        bundled = zf.read("tower/static/aedelgard-checks.yml")
    assert bundled == docs_copy.read_bytes()
