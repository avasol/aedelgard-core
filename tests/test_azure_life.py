"""AZURE PR LIFE (harness/azure_life.py into harness/pr_life.py).

Watched Azure DevOps pull requests are written into the same sealed record as
GitHub's and come out of the same board, marked as Azure's, beside GitHub's,
never instead of them. No model is asked; nothing here wakes the mind.
"""
from __future__ import annotations

import base64

import pytest
from flask import Flask

from harness import azure_life, azure_wake as aw, github_wake as gw, pr_life
from tower.azure_routes import register_azure

PR = "https://dev.azure.com/fabrikam/Fiber/_git/Web/pullrequest/12"
KEY = "azure:fabrikam/fiber/web#12"
BASE = {"resourceContainers": {"account": {"baseUrl": "https://dev.azure.com/fabrikam/"}}}
REPO = {"name": "Web", "project": {"name": "Fiber"}, "remoteUrl": "https://dev.azure.com/fabrikam/Fiber/_git/Web"}


@pytest.fixture
def on(tmp_path, monkeypatch):
    for var in ("AEDELGARD_GITHUB_WAKE", "GITHUB_TOKEN", "GH_TOKEN", "AZURE_DEVOPS_PAT", "AZURE_DEVOPS_EXT_PAT"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AEDELGARD_AZURE_WAKE", "webhook")
    monkeypatch.setenv("AZURE_DEVOPS_WEBHOOK_SECRET", "pw")
    monkeypatch.setenv("AEDELGARD_AZURE_WAKE_CAP_USD", "2")
    gw.configure(tmp_path)
    aw.configure(tmp_path)
    aw.watch(PR)
    yield tmp_path
    aw.configure(None)
    gw.configure(None)


def _pull(status="active", **over):
    return {"pullRequestId": 12, "title": "Add search", "status": status, "repository": REPO,
            "createdBy": {"displayName": "Ann"}, "creationDate": "2026-12-23T10:00:00Z",
            "lastMergeSourceCommit": {"commitId": "abc1234def"}, "lastMergeCommit": {"commitId": "m1"},
            "reviewers": [], **over}


def _build(bid, result=None, definition=7, name="CI", source="m1"):
    done = result is not None
    return {"id": bid, "status": "completed" if done else "inProgress", "result": result,
            "definition": {"id": definition, "name": name}, "sourceVersion": source,
            "sourceBranch": "refs/pull/12/merge", "repository": {"name": "Web"}, "project": {"name": "Fiber"},
            "startTime": "2026-12-23T10:05:00Z", "finishTime": "2026-12-23T10:09:00Z" if done else None}


def _row(root):
    return next(p for p in pr_life.board(root)["prs"] if p["key"] == KEY)


def test_service_hook_deliveries_build_the_record(on):
    azure_life.hear(dict(BASE, eventType="git.pullrequest.created", resource=_pull()))
    azure_life.hear(dict(BASE, eventType="build.complete", resource=_build(5, "failed")))
    azure_life.hear(dict(BASE, eventType="ms.vss-code.git-pullrequest-comment-event", resource={
        "pullRequest": {"pullRequestId": 12, "repository": REPO},
        "comment": {"id": 1, "content": "Why?", "commentType": "text", "publishedDate": "2026-12-23T10:10:00Z",
                    "author": {"displayName": "Bo"},
                    "_links": {"self": {"href": "https://x/threads/9/comments/1"}}}}))
    azure_life.hear(dict(BASE, eventType="git.pullrequest.updated",
                         resource=_pull(reviewers=[{"id": "a", "vote": 10, "displayName": "Bo"}])))
    row = _row(on)
    assert row["source"] == "azure" and row["title"] == "Add search" and row["author"] == "Ann"
    assert row["url"] == PR.replace("Fiber", "fiber").replace("Web", "web")
    assert [e["kind"] for e in row["entries"]] == ["opened", "check failed", "commented", "approved"]
    assert row["checks"] == {"passed": 0, "failed": 1, "running": 0} and row["broken"] == 0
    azure_life.hear(dict(BASE, eventType="git.pullrequest.updated",
                         resource=_pull("completed", closedDate="2026-12-23T11:00:00Z", closedBy={"displayName": "Cy"})))
    row = _row(on)
    assert row["state"] == "merged" and row["entries"][-1]["by"] == "Cy"


def test_unwatched_prs_are_not_written(on):
    azure_life.hear(dict(BASE, eventType="git.pullrequest.created", resource=_pull(pullRequestId=99)))
    assert pr_life.read("azure:fabrikam/fiber/web#99", on) is None


def test_look_reads_the_rest_api(on, monkeypatch):
    monkeypatch.setenv("AZURE_DEVOPS_PAT", "t")
    asked = []

    def get(url):
        asked.append(url)
        if "/threads" in url:
            return {"value": [{"id": 4, "threadContext": {"filePath": "/app.py"}, "comments": [
                {"id": 1, "content": "nit", "commentType": "text", "publishedDate": "2026-12-23T10:20:00Z",
                 "author": {"displayName": "Bo"}},
                {"id": 2, "content": "voted", "commentType": "system", "author": {"displayName": "Bo"}}]}]}
        if "/build/builds" in url:
            return {"value": [_build(8, "succeeded"), _build(9, definition=8, name="e2e"),
                              _build(3, "failed", source="old-merge")]}
        return _pull(reviewers=[{"id": "a", "vote": -10, "displayName": "Bo"},
                                {"id": "g", "vote": 10, "displayName": "[Web]\\Team", "isContainer": True}])
    azure_life.look(get)
    row = _row(on)
    assert row["checks"] == {"passed": 1, "failed": 0, "running": 1}         # the old merge commit's build is gone
    kinds = [e["kind"] for e in row["entries"]]
    assert kinds.count("commented") == 1 and "changes requested" in kinds and "approved" not in kinds
    assert all("dev.azure.com/fabrikam/fiber/_apis" in u for u in asked)


def test_github_look_leaves_azure_records_alone(on, monkeypatch):
    azure_life.hear(dict(BASE, eventType="git.pullrequest.created", resource=_pull()))
    asked = []
    pr_life.look(lambda url: asked.append(url) or {})
    assert asked == []


def test_both_sources_side_by_side_and_each_only_while_on(on, monkeypatch):
    monkeypatch.setenv("AEDELGARD_GITHUB_WAKE", "poll")
    monkeypatch.setenv("AEDELGARD_GITHUB_WAKE_CAP_USD", "2")
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    gw.watch("octo/loom#41")
    azure_life.hear(dict(BASE, eventType="git.pullrequest.created", resource=_pull()))
    board = pr_life.board(on)["prs"]
    assert [(p["key"], p["source"]) for p in board] == [("octo/loom#41", "github"), (KEY, "azure")]
    monkeypatch.delenv("AEDELGARD_AZURE_WAKE")
    assert [p["key"] for p in pr_life.board(on)["prs"]] == ["octo/loom#41"]


def test_unwatching_takes_it_off_the_board(on):
    azure_life.hear(dict(BASE, eventType="git.pullrequest.created", resource=_pull()))
    aw.unwatch(PR)
    assert pr_life.board(on)["prs"] == [] and pr_life.read(KEY, on)["dropped"] is True
    assert (on / "azure" / "life").is_dir() and not (on / "github" / "life").exists()


def test_the_webhook_route_writes_the_record(on):
    app = Flask(__name__)
    register_azure(app)
    auth = "Basic " + base64.b64encode(b"azure:pw").decode()
    r = app.test_client().post("/api/azure/webhook", json=dict(BASE, eventType="git.pullrequest.created",
                                                                 resource=_pull()), headers={"Authorization": auth})
    assert r.status_code == 202 and pr_life.read(KEY, on)["title"] == "Add search"
