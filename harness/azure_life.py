"""AZURE PR LIFE: watched Azure DevOps pull requests in the same sealed record
as GitHub's (harness/pr_life.py), so the chat page's strip shows them side by side.

Azure DevOps says the same kinds of things in other words. This module only
translates them into the shapes pr_life.fold already reads, then lets fold
write and seal them:

    a pull request   title, author, created, completed or abandoned, draft
    a source commit  "pushed" (Azure gives no push time either: "seen")
    builds           the newest build of each pipeline on the PR's merge
                     commit, as checks (a re-run replaces the build it repeats)
    votes            approved (10, 5) or asked for changes (-5, -10)
    comments         text comments, with the file for a line comment

It arrives the same two ways: ``hear`` for a service hook delivery that passed
the Basic-auth check, ``look`` for the REST API when there is a token. Looking
never wakes the mind: azure_wake keeps its own pace and rules.

Keys carry the source: 'azure:org/project/repo#12'. Records live in
<data_root>/azure/life/, beside GitHub's.
"""
from __future__ import annotations

import logging
import re
import urllib.error
import urllib.parse

from . import azure_wake as aw
from . import polite_get, pr_life

log = logging.getLogger("aedelgard.azure_life")

PREFIX = "azure:"
_MERGE_REF = re.compile(r"^refs/pull/(\d+)/merge$")


def key_of(pr: str) -> str:
    return PREFIX + pr


def watched(root=None) -> set:
    return {key_of(k) for k in aw.read_state(root)["prs"]}


# ── Azure's words in GitHub's shapes ────────────────────────────────────────

def _who(person) -> dict:
    return {"login": aw._who(person)}


def _pull(pr: str, p: dict) -> dict:
    status = p.get("status")
    ended = p.get("closedDate") if status in ("completed", "abandoned") else None
    return {"html_url": aw.pr_url(pr), "title": p.get("title") or "", "user": _who(p.get("createdBy")),
            "created_at": p.get("creationDate"),
            "updated_at": pr_life.gw._now(),            # Azure keeps no "last updated": what we hear is now
            "head": {"sha": (p.get("lastMergeSourceCommit") or {}).get("commitId") or ""},
            "state": "closed" if ended else "open", "draft": bool(p.get("isDraft")),
            "merged_at": ended if status == "completed" else None, "closed_at": ended,
            "merged_by": _who(p.get("closedBy")) if status == "completed" and p.get("closedBy") else None}


def _run(pr: str, b: dict) -> dict:
    org, project = pr.split("/")[:2]
    done = b.get("status") == "completed"
    return {"id": b.get("id"), "name": (b.get("definition") or {}).get("name") or "?",
            "check_suite": {"id": (b.get("definition") or {}).get("id")},
            "status": "completed" if done else "in_progress",
            "conclusion": ("success" if b.get("result") in aw.PASSED else "failure") if done else None,
            "html_url": aw._build_web(org, project, b),
            "started_at": b.get("startTime") or b.get("queueTime"), "completed_at": b.get("finishTime")}


def _reviews(pr: str, reviewers) -> list:
    out = []
    for r in reviewers or []:
        vote = r.get("vote")
        if vote not in aw.VOTES or r.get("isContainer"):
            continue
        out.append({"id": f"{r.get('id')}:{vote}", "state": "approved" if vote > 0 else "changes_requested",
                    "user": _who(r), "submitted_at": None, "html_url": aw.pr_url(pr)})
    return out


def _comments(pr: str, threads) -> list:
    out = []
    for t in threads or []:
        path = str(((t.get("threadContext") or {}).get("filePath")) or "")
        for c in t.get("comments") or []:
            if str(c.get("commentType") or "text").lower() != "text" or c.get("isDeleted"):
                continue
            out.append(("line" if path else "comment",
                        {"id": f"{t.get('id')}:{c.get('id')}", "created_at": c.get("publishedDate"),
                         "user": _who(c.get("author")), "path": path, "html_url": aw.pr_url(pr)}))
    return out


def current_builds(pr: str, builds, merge_commit: str) -> list:
    """The newest build of each pipeline, on the PR's current merge commit when Azure says which."""
    on = [b for b in builds if not merge_commit or b.get("sourceVersion") in ("", None, merge_commit)]
    return aw._latest_per_pipeline(on)


# ── the two ways it arrives ─────────────────────────────────────────────────

def hear(payload: dict, root=None) -> None:
    """Fold one service hook delivery, for the watched pull requests it names."""
    root = root or aw._DATA_ROOT
    kind = str(payload.get("eventType") or "")
    res = payload.get("resource") or {}
    seen = aw.read_state(root)["prs"]
    if kind == "ms.vss-code.git-pullrequest-comment-event":
        pull = res.get("pullRequest") or {}
        repo = aw._repo_of(payload, pull.get("repository") or {})
        pr = f"{repo}#{pull.get('pullRequestId')}"
        if repo and pr in seen:
            c = res.get("comment") or {}
            thread = aw._THREAD.search(str(((c.get("_links") or {}).get("self") or {}).get("href") or ""))
            pr_life.fold(key_of(pr), comments=_comments(pr, [{"id": thread.group(1) if thread else "?",
                                                              "comments": [c]}]), root=root)
    elif kind in ("git.pullrequest.created", "git.pullrequest.updated"):
        repo = aw._repo_of(payload, res.get("repository") or {})
        pr = f"{repo}#{res.get('pullRequestId')}"
        if repo and pr in seen:
            pr_life.fold(key_of(pr), pull=_pull(pr, res), reviews=_reviews(pr, res.get("reviewers")), root=root)
    elif kind == "build.complete":
        m = _MERGE_REF.match(str(res.get("sourceBranch") or ""))
        project = (res.get("project") or {}).get("name") or ""
        org = aw._org(payload, res.get("url"))
        if not (m and org and project):
            return
        prefix, repo = aw._names(org, project) + "/", str((res.get("repository") or {}).get("name") or "").lower()
        for pr in seen:
            if pr.startswith(prefix) and pr.endswith(f"#{m.group(1)}") and (
                    not repo or pr[len(prefix):].split("#")[0] == repo):
                row = pr_life.read(key_of(pr), root) or {}
                pr_life.fold(key_of(pr), sha=row.get("sha") or "", runs=[_run(pr, res)], root=root)


def look(get=None, root=None) -> None:
    """Ask Azure DevOps about every watched pull request, and once more about one
    that just left the watch because it ended."""
    get, root = get or aw._get, root or aw._DATA_ROOT
    q = urllib.parse.quote
    rows = {r["key"]: r for r in pr_life._rows(root) if r["key"].startswith(PREFIX)}
    leaving = {k for k, r in rows.items() if r["state"] not in pr_life.ENDED and not r.get("dropped")}
    for key in sorted(watched(root) | leaving):
        pr = key[len(PREFIX):]
        org, project, rest = pr.split("/", 2)
        repo, num = rest.split("#")
        api = f"{aw._api(org, project)}/git/repositories/{q(repo)}/pullRequests/{num}"
        try:
            p = get(f"{api}?{aw.API}") or {}
            threads = (get(f"{api}/threads?{aw.API}") or {}).get("value") or []
            builds = current_builds(pr, aw.pr_builds(pr, get), (p.get("lastMergeCommit") or {}).get("commitId") or "")
            pull = _pull(pr, p)
            pr_life.fold(key, pull=pull, comments=_comments(pr, threads), reviews=_reviews(pr, p.get("reviewers")),
                         sha=pull["head"]["sha"], runs=[_run(pr, b) for b in builds], whole=True, root=root)
        except Exception as e:  # noqa: BLE001 - one PR's failure never stops the rest
            log.warning(f"Azure PR life: look at {pr} failed: {e}")
            pr_life._say_error(key, f"Azure DevOps answered {e.code}" if isinstance(e, urllib.error.HTTPError)
                               else "Azure DevOps asked us to slow down" if isinstance(e, polite_get.Paused)
                               else "Azure DevOps could not be reached", root)
