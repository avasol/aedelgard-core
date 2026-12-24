"""Acceptance tests for pr_life.in_flight_count and wake-poll pr_life sync.

``pr_life.in_flight_count`` counts watched GitHub and Azure DevOps pull requests
whose checks are currently in flight (either running in their sealed life record,
or newly registered in ``watch.json`` within ``FRESH_WATCH_SEC`` awaiting their
first snapshot), using pure disk reads and zero network calls. Dormant watched
PRs whose checks already finished or have no runs count as 0.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone

import pytest

from harness import azure_wake as aw
from harness import github_wake as gw
from harness import pr_life


def _iso(seconds_ago: float = 0.0) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pull(num=7, state="open", sha="aaaaaaa1", merged_at=None):
    return {
        "number": num,
        "title": f"PR {num}",
        "html_url": f"https://github.com/octo/alpha/pull/{num}",
        "state": state,
        "merged": bool(merged_at),
        "merged_at": merged_at,
        "closed_at": merged_at if state == "closed" else None,
        "user": {"login": "ada"},
        "created_at": _iso(600),
        "updated_at": _iso(30),
        "head": {"sha": sha},
    }


def _check_run(rid, name="Test gate", status="in_progress", conclusion=None, suite=1):
    return {
        "id": rid,
        "name": name,
        "status": status,
        "conclusion": conclusion if status == "completed" else None,
        "started_at": _iso(60),
        "completed_at": _iso(5) if status == "completed" else None,
        "check_suite": {"id": suite},
        "html_url": f"https://github.com/octo/alpha/runs/{rid}",
    }


@pytest.fixture(autouse=True)
def _clean_wake_roots(monkeypatch):
    for var in ("AEDELGARD_GITHUB_WAKE", "GITHUB_WEBHOOK_SECRET", "GH_TOKEN",
                "GITHUB_TOKEN", "AEDELGARD_AZURE_WAKE", "AZURE_DEVOPS_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    gw.configure(None)
    aw.configure(None)
    yield
    gw.configure(None)
    aw.configure(None)


def test_in_flight_count_fresh_watch_running_dormant_and_ended(tmp_path):
    # Empty root -> 0
    assert pr_life.in_flight_count(tmp_path) == 0

    # Newly watched PR without a life snapshot yet counts as 1 while fresh, 0 once stale.
    gw.watch("octo/alpha#7", root=tmp_path)
    assert pr_life.in_flight_count(tmp_path) == 1
    assert pr_life.in_flight_count(tmp_path, now=time.time() + pr_life.FRESH_WATCH_SEC + 30) == 0

    # Once folded with an open PR and a running check, it counts as 1 regardless of watch age.
    pr_life.fold("octo/alpha#7", pull=_pull(7), sha="aaaaaaa1",
                 runs=[_check_run(1, status="in_progress")], whole=True, root=tmp_path)
    assert pr_life.in_flight_count(tmp_path, now=time.time() + 86400) == 1

    # Add a dormant watched PR with no runs (like an older external/draft PR): still 1, not 2.
    gw.watch("octo/alpha#8", root=tmp_path)
    pr_life.fold("octo/alpha#8", pull=_pull(8), sha="bbbbbbb2", runs=[], whole=True, root=tmp_path)
    assert pr_life.in_flight_count(tmp_path) == 1

    # Add an Azure watched PR: counts as 1 while freshly watched before its first snapshot,
    # 0 once stale without a snapshot, and 1 again once folded with a running build -> total 2.
    aw.watch("contoso/proj/repo#12", root=tmp_path)
    assert pr_life.in_flight_count(tmp_path) == 2
    assert pr_life.in_flight_count(tmp_path, now=time.time() + pr_life.FRESH_WATCH_SEC + 30) == 1
    pr_life.fold(
        "azure:contoso/proj/repo#12",
        pull=_pull(12),
        sha="ccccccc3",
        runs=[_check_run(2, status="in_progress")],
        whole=True,
        root=tmp_path,
    )
    assert pr_life.in_flight_count(tmp_path) == 2

    # When octo/alpha#7's check finishes, count drops to 1.
    pr_life.fold("octo/alpha#7", pull=_pull(7), sha="aaaaaaa1",
                 runs=[_check_run(1, status="completed", conclusion="success")],
                 whole=True, root=tmp_path)
    assert pr_life.in_flight_count(tmp_path) == 1

    # If the Azure PR merges (even if an old run entry were incomplete), ENDED state excludes it -> 0.
    pr_life.fold(
        "azure:contoso/proj/repo#12",
        pull=_pull(12, state="closed", merged_at=_iso(1)),
        sha="ccccccc3",
        runs=[_check_run(2, status="in_progress")],
        whole=True,
        root=tmp_path,
    )
    assert pr_life.in_flight_count(tmp_path) == 0


def test_in_flight_count_with_default_root_gates_on_ready(tmp_path, monkeypatch):
    # With no configured wake door, root=None returns 0 without error.
    assert pr_life.in_flight_count() == 0

    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("GITHUB_TOKEN", "synthetic-token")
    gw.configure(tmp_path)
    gw.save_settings({"door": "poll", "cap_usd": 5})
    gw.watch("octo/alpha#7")
    pr_life.fold("octo/alpha#7", pull=_pull(7), sha="aaaaaaa1",
                 runs=[_check_run(1, status="in_progress")], whole=True, root=tmp_path)
    assert pr_life.in_flight_count() == 1

    # Turning the GitHub door off makes root=None report 0 (matching pr_life.board).
    gw.save_settings({"door": "off", "cap_usd": 5})
    assert pr_life.in_flight_count() == 0


def test_watch_nudges_pr_life_loop_and_github_poll_once_updates_pr_life(tmp_path):
    pr_life._asked = float("-inf")
    gw.watch("octo/alpha#7", root=tmp_path)
    assert time.monotonic() - pr_life._asked < 5.0

    pr_life._asked = float("-inf")
    aw.watch("contoso/proj/repo#12", root=tmp_path)
    assert time.monotonic() - pr_life._asked < 5.0
    aw.unwatch("contoso/proj/repo#12", root=tmp_path)

    # Seed running check in pr_life, then run github_wake.poll_once returning completed green check.
    pr_life.fold("octo/alpha#7", pull=_pull(7), sha="aaaaaaa1",
                 runs=[_check_run(1, status="in_progress")], whole=True, root=tmp_path)
    assert pr_life.in_flight_count(tmp_path) == 1

    done_run = _check_run(1, status="completed", conclusion="success")
    done_run["completed_at"] = _iso(-5)  # newer than watch 'since'

    def fake_get(url):
        if url.endswith("/pulls/7"):
            return _pull(7)
        if "/comments" in url or "/reviews" in url:
            return []
        if "/check-runs" in url:
            return {"check_runs": [done_run]}
        raise AssertionError(f"unexpected url {url}")

    events, closed = gw.poll_once(get=fake_get, root=tmp_path)
    assert any(e["rule"] == "checks_green" for e in events)
    assert closed == []
    # Before the wake turn even runs, pr_life on disk already knows checks finished!
    assert pr_life.in_flight_count(tmp_path) == 0


def test_azure_poll_once_updates_pr_life_in_flight_count(tmp_path):
    aw.watch("contoso/proj/repo#12", root=tmp_path)
    pr_life.fold(
        "azure:contoso/proj/repo#12",
        pull=_pull(12),
        sha="ccccccc3",
        runs=[_check_run(2, status="in_progress")],
        whole=True,
        root=tmp_path,
    )
    assert pr_life.in_flight_count(tmp_path) == 1

    az_pull = {
        "pullRequestId": 12,
        "title": "PR 12",
        "status": "active",
        "creationDate": _iso(600),
        "createdBy": {"uniqueName": "ada"},
        "lastMergeSourceCommit": {"commitId": "ccccccc3"},
        "lastMergeCommit": {"commitId": "ddddddd4"},
        "reviewers": [],
    }
    az_build = {
        "id": 99,
        "status": "completed",
        "result": "succeeded",
        "sourceBranch": "refs/pull/12/merge",
        "sourceVersion": "ddddddd4",
        "startTime": _iso(60),
        "finishTime": _iso(-5),
        "definition": {"id": 5, "name": "CI"},
    }

    def fake_azure_get(url):
        if "/threads?" in url:
            return {"value": []}
        if "/pullRequests/12?" in url:
            return az_pull
        if "/builds?" in url:
            return {"value": [az_build]}
        raise AssertionError(f"unexpected azure url {url}")

    events, closed = aw.poll_once(get=fake_azure_get, root=tmp_path)
    assert any(e["rule"] == "checks_green" for e in events)
    assert closed == []
    assert pr_life.in_flight_count(tmp_path) == 0

