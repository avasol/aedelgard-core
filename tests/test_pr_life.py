"""PR LIFE (harness/pr_life.py): the chat page's record of each watched pull
request holds what GitHub reported, once, in order, sealed; and asks no model."""
from __future__ import annotations

import asyncio
import gc
import hashlib
import hmac
import json
import types
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest
from flask import Flask

from harness import github_wake as gw, polite_get, pr_life
from tower.github_routes import register_github

KEY = "octo/alpha#7"


def _t(minutes_ago):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pull(updated=30, sha="aaaaaaa1", **over):
    return {"number": 7, "title": "Teach the loom", "html_url": "https://github.com/octo/alpha/pull/7", "state": "open",
            "user": {"login": "ada"}, "created_at": _t(60), "updated_at": _t(updated), "head": {"sha": sha}, **over}


def _run(rid, name, conclusion="success", status="completed", suite=1):
    return {"id": rid, "name": name, "status": status, "conclusion": conclusion if status == "completed" else None,
            "started_at": _t(20), "completed_at": _t(10) if status == "completed" else None, "check_suite": {"id": suite},
            "html_url": f"https://github.com/octo/alpha/runs/{rid}"}


@pytest.fixture
def root(tmp_path, monkeypatch):
    for var in ("AEDELGARD_GITHUB_WAKE", "GITHUB_WEBHOOK_SECRET", "GH_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("GITHUB_TOKEN", "synthetic")
    gw.configure(tmp_path)
    gw.save_settings({"door": "poll", "cap_usd": 5})
    gw.watch(KEY)
    polite_get.forget()
    yield tmp_path
    gw.configure(None)


class GitHub:
    """The REST answers for one pull request."""
    def __init__(self):
        self.pull, self.runs, self.reviews, self.comments, self.urls = _pull(), [], [], [], []

    def __call__(self, url):
        self.urls.append(url)
        if "/check-runs" in url:
            return {"check_runs": self.runs}
        if "/reviews" in url:
            return self.reviews
        if "/issues/7/comments" in url:
            return self.comments
        return [] if "/comments" in url else self.pull


def _kinds():
    return [e["kind"] for e in pr_life.read(KEY)["entries"]]


def test_a_life_from_opened_to_merged_is_written_once_and_in_order(root):
    hub = GitHub()
    hub.runs = [_run(1, "lint", status="in_progress"), _run(2, "unit", status="queued")]
    pr_life.look(hub)
    hub.runs = [_run(1, "lint"), _run(2, "unit", "failure")]
    pr_life.look(hub)
    pr_life.look(hub)
    assert _kinds() == ["opened", "checks running", "check failed"]
    assert pr_life.board()["prs"][0]["checks"] == {"passed": 1, "failed": 1, "running": 0}

    hub.pull = _pull(updated=5, sha="bbbbbbb2")                 # a fix is pushed, its checks already began
    hub.runs = [_run(3, "lint", suite=2), _run(4, "unit", suite=2)]
    hub.reviews = [{"id": 9, "state": "APPROVED", "user": {"login": "bo"}, "submitted_at": _t(3), "html_url": "https://github.com/r"}]
    pr_life.look(hub)
    hub.pull = _pull(updated=1, sha="bbbbbbb2", state="closed", merged_at=_t(1), closed_at=_t(1), merged_by={"login": "ada"})
    pr_life.look(hub)
    assert _kinds() == ["opened", "checks running", "check failed", "pushed", "checks passed", "approved", "merged"]
    push = pr_life.read(KEY)["entries"][3]
    assert push["at"] is None and push["seen"]                  # GitHub gave no time, so none is claimed

    gw.offer([], [KEY])                                         # the watch lets go of an ended PR
    row = pr_life.board()["prs"][0]
    assert (row["state"], row["broken"], row["total"]) == ("merged", 0, 7)
    asked = len(hub.urls)
    pr_life.look(hub)
    assert len(hub.urls) == asked                               # an ended PR is asked about no more


@pytest.mark.parametrize("ending", ["merged", "closed"])
@pytest.mark.parametrize("still_watched", [False, True])
def test_an_ended_pr_leaves_the_page_after_an_hour_and_keeps_its_record(root, ending, still_watched):
    def end(ago):
        over = {"merged_at": _t(ago)} if ending == "merged" else {}
        pr_life._path(KEY).unlink(missing_ok=True)
        pr_life.fold(KEY, pull=_pull(updated=ago, state="closed", closed_at=_t(ago), **over))
    if not still_watched:
        gw.offer([], [KEY])
    end(58)
    assert [p["key"] for p in pr_life.board()["prs"]] == [KEY]
    end(62)
    assert pr_life.board() == {"prs": []}
    assert pr_life.read(KEY)["state"] in pr_life.ENDED


def test_what_arrives_late_never_rewinds_the_state(root):
    pr_life.fold(KEY, pull=_pull(updated=5, sha="bbbbbbb2"))
    pr_life.fold(KEY, pull=_pull(updated=9, sha="aaaaaaa1", draft=True))
    row = pr_life.read(KEY)
    assert (row["state"], row["sha"]) == ("open", "bbbbbbb2")
    pr_life.fold(KEY, pull=_pull(updated=4, sha="ccccccc3"))
    pr_life.fold(KEY, sha="bbbbbbb2", runs=[_run(1, "lint", "cancelled")])
    row = pr_life.read(KEY)
    assert row["sha"] == "ccccccc3" and row["runs"] == {} and "check failed" not in _kinds()


def test_a_rerun_replaces_the_run_it_repeats(root):
    pr_life.fold(KEY, pull=_pull(), sha="aaaaaaa1", runs=[_run(1, "unit", "failure")])
    pr_life.fold(KEY, sha="aaaaaaa1", runs=[_run(2, "unit")])
    assert pr_life.board()["prs"][0]["checks"] == {"passed": 1, "failed": 0, "running": 0}
    assert _kinds() == ["opened", "check failed", "checks passed"]


@pytest.mark.parametrize("harm", ["edit", "remove", "swap"])
def test_a_changed_record_breaks_its_seal(root, harm):
    pr_life.fold(KEY, pull=_pull(), sha="aaaaaaa1", runs=[_run(1, "unit", "failure"), _run(2, "lint", "failure")])
    path = pr_life._path(KEY)
    row = json.loads(path.read_text(encoding="utf-8"))
    entries = row["entries"]
    assert len(entries) == 3 and pr_life.broken_at(entries) == 0
    if harm == "edit":
        entries[1]["kind"] = "checks passed"
    elif harm == "remove":
        del entries[1]
    else:
        entries[1], entries[2] = entries[2], entries[1]
    path.write_text(json.dumps(row), encoding="utf-8")
    assert pr_life.board()["prs"][0]["broken"] == 2


def test_the_next_look_asks_only_for_newer_comments(root):
    hub = GitHub()
    hub.comments = [{"id": 1, "user": {"login": "bo"}, "created_at": _t(8), "body": "why?", "html_url": "https://github.com/c"}]
    pr_life.look(hub)
    pr_life.look(hub)
    assert _kinds() == ["opened", "commented"]
    assert any(f"since={hub.comments[0]['created_at']}" in u for u in hub.urls)
    assert "why?" not in pr_life._path(KEY).read_text(encoding="utf-8")      # the words stay on GitHub


def test_a_failed_look_says_so_and_keeps_what_was_known(root):
    pr_life.look(GitHub())
    before = pr_life.read(KEY)

    def down(url):
        raise urllib.error.HTTPError(url, 502, "Bad Gateway", {}, None)
    pr_life.look(down)
    row = pr_life.board()["prs"][0]
    assert row["error"] == "GitHub answered 502"
    assert (row["state"], row["checked"], row["entries"]) == ("open", before["checked"], before["entries"])
    pr_life.look(GitHub())
    assert pr_life.board()["prs"][0]["error"] == ""


def test_unwatching_takes_it_off_the_page_and_watching_brings_it_back(root):
    hub = GitHub()
    pr_life.look(hub)
    gw.unwatch(KEY)
    asked = len(hub.urls)
    pr_life.look(hub)
    assert pr_life.board() == {"prs": []} and len(hub.urls) == asked
    gw.watch(KEY)
    assert pr_life.board()["prs"][0]["total"] == 1
    gw.save_settings({"door": "off"})
    assert pr_life.board() == {"prs": []}


def test_a_signed_delivery_is_on_the_board_at_once_without_a_token(root, monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN")
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", "s")
    gw.save_settings({"door": "webhook"})
    app = Flask(__name__)
    register_github(app, root)
    client = app.test_client()

    def send(event, payload, secret=b"s"):
        raw = json.dumps({"repository": {"full_name": "Octo/Alpha"}, **payload}).encode()
        sig = "sha256=" + hmac.new(secret, raw, hashlib.sha256).hexdigest()
        return client.post("/api/github/webhook", data=raw, headers={"X-GitHub-Event": event, "X-Hub-Signature-256": sig}).status_code
    assert client.get("/api/github/life").get_json()["prs"] == [{"key": KEY, "source": "github", "state": "", "entries": [], "total": 0, "broken": 0}]
    opened = {"action": "synchronize", "pull_request": _pull()}
    assert send("pull_request", opened, secret=b"forged") == 401 and pr_life.read(KEY) is None
    assert send("pull_request", opened) == 202
    link = {"number": 7, "head": {"sha": "aaaaaaa1"}}
    send("check_run", {"action": "created", "check_run": {**_run(1, "unit", status="queued"), "head_sha": "aaaaaaa1", "pull_requests": [link]}})
    send("check_run", {"action": "completed", "check_run": {**_run(1, "unit"), "head_sha": "aaaaaaa1", "pull_requests": [link]}})
    send("pull_request", {"action": "synchronize", "pull_request": _pull(number=8)})        # nobody watches 8
    send("pull_request", {"action": "closed", "pull_request": _pull(updated=1, state="closed", merged_at=_t(1), merged=True,
                                                                   merged_by={"login": "ada"})})
    prs = client.get("/api/github/life").get_json()["prs"]
    assert [p["key"] for p in prs] == [KEY] and prs[0]["state"] == "merged"
    assert _kinds() == ["opened", "checks running", "checks passed", "merged"]


def test_it_looks_often_only_while_a_page_is_open(root, monkeypatch):
    looks = []
    monkeypatch.setattr(pr_life, "look", lambda: looks.append(1))

    async def no_wait(_s):
        return None
    monkeypatch.setattr(pr_life.asyncio, "sleep", no_wait)
    ticks = int(pr_life.IDLE_LOOK_SEC / pr_life.LOOK_SEC)
    monkeypatch.setattr(pr_life, "_asked", float("-inf"))
    asyncio.run(pr_life.loop(max_ticks=ticks))
    assert len(looks) == 1
    pr_life.board()
    asyncio.run(pr_life.loop(max_ticks=ticks))
    assert len(looks) == 1 + ticks


def test_github_task_is_a_task_and_cancels_cleanly_on_stop(root, monkeypatch):
    monkeypatch.setattr(gw, "poll_once", lambda: ([], set()))
    monkeypatch.setattr(pr_life, "look", lambda: None)

    async def exercise():
        unhandled = []
        ev_loop = asyncio.get_running_loop()
        ev_loop.set_exception_handler(lambda _l, ctx: unhandled.append(ctx.get("message", str(ctx))))
        sched = types.SimpleNamespace(_memory_dir=root / "memory", _github_task=None)
        gw.start(sched)
        assert isinstance(sched._github_task, asyncio.Task)
        await asyncio.sleep(0)
        # Scheduler.stop() cancels _github_task synchronously without awaiting it.
        sched._github_task.cancel()
        await asyncio.sleep(0)
        assert [t for t in asyncio.all_tasks() if t is not asyncio.current_task()] == []
        sched._github_task = None
        gc.collect()
        await asyncio.sleep(0)
        assert unhandled == []

    asyncio.run(exercise())
