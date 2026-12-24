"""PR LIFE: what GitHub has said about each watched pull request, kept over time.

The chat page shows every pull request on the watch list (harness/github_wake.py)
as it stands now and how it got there: opened, pushed, checks, reviews, comments,
merged. Zero-prompt: no model is asked, and nothing here enters the prompt.

Every entry is a fact GitHub reported, in a delivery or an answer; what the mind
says about a pull request is never written here. It arrives two ways, both
folded by ``fold``:

    hear   a signed webhook delivery, the moment GitHub sends it
    look   the REST API, when there is a token: every LOOK_SEC while a page is
           open, every POLL_SEC otherwise. Requests carry the last ETag, and an
           answer of "not modified" does not count against GitHub's rate limit.

Looking here never wakes the mind: github_wake keeps its own pace and rules.

Seals: each entry carries the SHA-256 of itself and of the entry before it, so
an entry edited, removed from the middle or moved shows as a broken seal. The
seals live on this disk beside the entries: they catch a quiet edit, not someone
who rewrites the whole file. Each entry links to GitHub, which is the authority.

State: <data_root>/github/life/<owner>__<repo>__<number>.json, one file per PR.

Azure DevOps pull requests the mind watches (harness/azure_wake.py) are kept
the same way, sealed the same way, and shown beside GitHub's: harness/azure_life.py
translates what Azure says into these shapes. Their keys start with "azure:"
and their records live in <data_root>/azure/life/.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import github_wake as gw
from .atomic_write import write_text_atomic

log = logging.getLogger("aedelgard.pr_life")

LOOK_SEC = 20.0           # while a page is open
LOOKED_FOR = 60.0         # a page counts as open this long after it last asked
FRESH_WATCH_SEC = 600     # a PR watched this recently may have checks we have not seen yet
KEEP_ENDED_H = 24         # a merged or closed PR stays on the page this long
SHOWN_ENTRIES = 60        # newest entries sent to the page; the file keeps them all
ENDED = ("merged", "closed")

_LOCK = threading.Lock()
_ETAGS: dict = {}         # url -> (etag, answer)
_asked = float("-inf")    # time.monotonic() when a page last asked for the board


# ── the file and its seals ──────────────────────────────────────────────────

AZURE = "azure:"


def _path(key: str, root=None) -> Path:
    source, name = ("azure", key[len(AZURE):]) if key.startswith(AZURE) else ("github", key)
    return Path(root or gw._DATA_ROOT) / source / "life" / (name.replace("/", "__").replace("#", "__") + ".json")


def read(key: str, root=None) -> dict | None:
    try:
        row = json.loads(_path(key, root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return row if isinstance(row, dict) and isinstance(row.get("entries"), list) else None


def _seal(entry: dict, before: str) -> str:
    plain = {k: v for k, v in entry.items() if k != "seal"}
    return hashlib.sha256((before + json.dumps(plain, sort_keys=True, ensure_ascii=False)).encode("utf-8")).hexdigest()


def broken_at(entries: list) -> int:
    """The number of the first entry whose seal does not hold; 0 when all hold."""
    before = ""
    for n, entry in enumerate(entries, 1):
        if not isinstance(entry, dict) or entry.get("seal") != _seal(entry, before):
            return n
        before = entry["seal"]
    return 0


# ── folding what GitHub said into the record ────────────────────────────────

def tally(runs: dict) -> dict:
    out = {"passed": 0, "failed": 0, "running": 0}
    for run in runs.values():
        kind = ("running" if run["status"] != "completed" else
                "passed" if run["conclusion"] in gw.PASSED else "failed")
        out[kind] += 1
    return out


def _verdict(runs: dict) -> str:
    t = tally(runs)
    return "running" if t["running"] else "failed" if t["failed"] else "passed" if t["passed"] else ""


def _login(user) -> str:
    return (user or {}).get("login") or "?"


def _fold_pull(row: dict, pull: dict, add) -> None:
    url, sha = pull.get("html_url") or "", (pull.get("head") or {}).get("sha") or row["sha"]
    row.update(title=pull.get("title") or "", url=url, author=_login(pull.get("user")),
               updated=str(pull.get("updated_at") or ""))
    add("opened", "opened", pull.get("created_at"), row["author"], row["title"], url)
    _fold_sha(row, sha, add)
    merged, was = pull.get("merged_at"), row["state"]
    row["state"] = ("merged" if merged else "closed" if pull.get("state") == "closed"
                    else "draft" if pull.get("draft") else "open")
    if row["state"] == was:
        return
    row["ended"] = (merged or pull.get("closed_at")) if row["state"] in ENDED else None
    if row["state"] in ENDED:
        by = _login(pull.get("merged_by")) if merged and pull.get("merged_by") else ""
        add(f"{row['state']}:{row['ended']}", row["state"], row["ended"], by, "", url)
    elif was in ENDED:
        add(f"reopened:{row['updated']}", "reopened", row["updated"], "", "", url)
    elif was:
        add(f"{row['state']}:{row['updated']}", "ready" if row["state"] == "open" else "draft",
            row["updated"], "", "", url)


def _fold_sha(row: dict, sha: str, add) -> None:
    if sha and sha != row["sha"]:
        if row["sha"]:
            # GitHub gives no time for a push: the entry says when it was seen
            add(f"push:{sha}:{row['updated']}", "pushed", None, "", sha[:7],
                f"{row['url']}/commits/{sha}" if row["url"] else "")
            row["past"].append(row["sha"])
        row["sha"], row["runs"] = sha, {}


def _fold_runs(row: dict, runs: list, whole: bool, add) -> None:
    before = _verdict(row["runs"])
    if whole:
        row["runs"] = {}
    for run in runs:
        name = run.get("name") or "?"
        # a re-run replaces the run it repeats: same suite, same name
        row["runs"][f"{(run.get('check_suite') or {}).get('id')}:{name}"] = {
            "id": run.get("id"), "status": run.get("status"), "conclusion": run.get("conclusion")}
        if run.get("status") == "completed" and run.get("conclusion") not in gw.PASSED:
            add(f"failed:{run.get('id')}", "check failed", run.get("completed_at"), "", name,
                run.get("html_url") or run.get("details_url") or "")
    now = _verdict(row["runs"])
    if now == before or now not in ("running", "passed"):
        return
    ids = hashlib.sha256(repr(sorted(str(r["id"]) for r in row["runs"].values())).encode()).hexdigest()[:12]
    times = [t for t in (r.get("started_at" if now == "running" else "completed_at") for r in runs) if t]
    count = len(row["runs"])
    add(f"{now}:{row['sha']}:{ids}", "checks running" if now == "running" else "checks passed",
        (min if now == "running" else max)(times, default=None), "",
        "" if now == "running" else f"{count} check{'' if count == 1 else 's'}",
        f"{row['url']}/checks" if row["url"] else "")


def _fold_review(row: dict, review: dict, add) -> None:
    state = str(review.get("state") or "").lower()
    if state not in ("approved", "changes_requested", "commented"):
        return
    if state == "commented" and not (review.get("body") or "").strip():
        return                                       # the wrapper of its line comments
    add(f"review:{review.get('id')}", {"approved": "approved", "changes_requested": "changes requested"}.get(state, "reviewed"),
        review.get("submitted_at"), _login(review.get("user")), "", review.get("html_url") or "")


def fold(key: str, *, pull=None, sha="", runs=None, whole=False, reviews=(), comments=(), root=None) -> dict:
    """Write what GitHub said about ``key`` into its record; returns the record.
    Told the same thing twice, it writes it once."""
    with _LOCK:
        row = read(key, root) or {"key": key, "title": "", "url": "", "author": "", "state": "", "sha": "",
                                  "updated": "", "ended": None, "past": [], "runs": {}, "entries": []}
        known, fresh = {e.get("id") for e in row["entries"] if isinstance(e, dict)}, []

        def add(eid, kind, at, by, text, url):
            if eid not in known:
                known.add(eid)
                fresh.append({"id": eid, "kind": kind, "at": at or None, "by": by, "text": str(text)[:200], "url": url})

        # what comes late (an older answer, a check on a commit since replaced) never rewinds the state
        late = str(pull.get("updated_at") or "") < row["updated"] if pull else sha in row["past"]
        if pull and not late:
            _fold_pull(row, pull, add)
        if runs is not None and not late:
            _fold_sha(row, sha, add)
            _fold_runs(row, runs, whole, add)
        for review in reviews:
            _fold_review(row, review, add)
        for prefix, c in comments:
            add(f"{prefix}:{c.get('id')}", "commented", c.get("created_at"), _login(c.get("user")),
                c.get("path") or "", c.get("html_url") or "")
        now = gw._now()
        row["checked"], row["error"] = now, ""
        started = min((str(r["started_at"]) for r in runs or [] if r.get("started_at")), default=now)
        for entry in sorted(fresh, key=lambda e: e["at"] or started):   # a push comes before its checks
            entry["seen"] = now
            entry["seal"] = _seal(entry, (row["entries"][-1].get("seal") or "") if row["entries"] else "")
            row["entries"].append(entry)
        _write(row, root)
    return row


def _write(row: dict, root=None) -> None:
    path = _path(row["key"], root)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_text_atomic(path, json.dumps(row, indent=1, ensure_ascii=False))


# ── the two ways it arrives ─────────────────────────────────────────────────

def hear(event: str, payload: dict, root=None) -> None:
    """Fold one verified webhook delivery, for the watched PRs it names."""
    repo = ((payload.get("repository") or {}).get("full_name") or "").lower()
    watched = gw.read_state(root)["prs"]
    pull = payload.get("pull_request") or {}
    number = pull.get("number") or (payload.get("issue") or {}).get("number")
    key, action = f"{repo}#{number}", payload.get("action")
    if event == "check_run":
        run = payload.get("check_run") or {}
        for pr in run.get("pull_requests") or []:
            key = f"{repo}#{pr.get('number')}"
            if key in watched and run.get("head_sha") == (pr.get("head") or {}).get("sha"):
                fold(key, sha=run["head_sha"], runs=[run], root=root)
    elif key not in watched:
        return
    elif event == "pull_request":
        fold(key, pull=pull, root=root)
    elif event == "pull_request_review" and action == "submitted":
        fold(key, reviews=[payload.get("review") or {}], root=root)
    elif event == "pull_request_review_comment" and action == "created":
        fold(key, comments=[("line", payload.get("comment") or {})], root=root)
    elif event == "issue_comment" and action == "created":
        fold(key, comments=[("comment", payload.get("comment") or {})], root=root)


def _get(url: str):
    """GET with the last ETag; "not modified" gives back the answer we have."""
    etag, answer = _ETAGS.get(url, ("", None))
    headers = {"Authorization": f"Bearer {gw.token()}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "aedelgard-body"}
    if etag:
        headers["If-None-Match"] = etag
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20) as resp:
            answer = json.loads(resp.read().decode("utf-8"))
            if len(_ETAGS) > 500:
                _ETAGS.clear()
            _ETAGS[url] = (resp.headers.get("ETag") or "", answer)
    except urllib.error.HTTPError as e:
        if e.code != 304:
            raise
    return answer


def _newest(row, prefix: str) -> str:
    """When the newest comment we hold was written, so the next look starts there."""
    at = [e.get("at") or "" for e in (row or {}).get("entries", []) if str(e.get("id")).startswith(prefix + ":")]
    return f"&since={max(at)}" if at else ""


def look(get=_get, root=None) -> None:
    """Ask GitHub about every watched PR, and once more about one that just left
    the watch because it ended."""
    watched = gw.read_state(root)["prs"]
    rows = {r["key"]: r for r in _rows(root) if not r["key"].startswith(AZURE)}
    leaving = {k for k, r in rows.items() if r["state"] not in ENDED and not r.get("dropped")}
    for key in sorted(set(watched) | leaving):
        repo, num = key.split("#")
        api = f"https://api.github.com/repos/{repo}"
        try:
            pull = get(f"{api}/pulls/{num}")
            sha = (pull.get("head") or {}).get("sha") or ""
            comments = [(prefix, c) for prefix, path in (("comment", "issues"), ("line", "pulls"))
                        for c in get(f"{api}/{path}/{num}/comments?per_page=100{_newest(rows.get(key), prefix)}")]
            fold(key, pull=pull, comments=comments, reviews=get(f"{api}/pulls/{num}/reviews?per_page=100"),
                 sha=sha, runs=get(f"{api}/commits/{sha}/check-runs?per_page=100").get("check_runs") or [],
                 whole=True, root=root)
        except Exception as e:  # noqa: BLE001 - one PR's failure never stops the rest
            log.warning(f"PR life: look at {key} failed: {e}")
            _say_error(key, f"GitHub answered {e.code}" if isinstance(e, urllib.error.HTTPError)
                       else "GitHub could not be reached", root)


def _say_error(key: str, text: str, root=None) -> None:
    with _LOCK:
        row = read(key, root)
        if row and row.get("error") != text:
            row["error"] = text
            _write(row, root)


def drop(key: str, root=None, dropped=True) -> None:
    """Unwatched by hand: off the page, its record kept. Watched again: back on it."""
    with _LOCK:
        row = read(key, root)
        if row:
            row["dropped"] = dropped
            _write(row, root)


async def loop(max_ticks=None):
    """Look every LOOK_SEC while a page is open, every POLL_SEC otherwise."""
    ticks, since = 0, gw.POLL_SEC
    try:
        while max_ticks is None or ticks < max_ticks:
            ticks += 1
            try:
                open_page = time.monotonic() - _asked < LOOKED_FOR
                if open_page or since >= gw.POLL_SEC:
                    from . import azure_life, azure_wake as aw
                    looks = [f for f, on in ((look, gw.ready() and gw.token()),
                                             (azure_life.look, aw.ready() and aw.token())) if on]
                    if looks:
                        since = 0.0
                    for fn in looks:
                        await asyncio.get_running_loop().run_in_executor(None, fn)
            except Exception as e:  # noqa: BLE001
                log.warning(f"PR life tick failed: {e}")
            await asyncio.sleep(LOOK_SEC)
            since += LOOK_SEC
    except asyncio.CancelledError:
        pass      # Scheduler.stop(): the body is going down, not an error


# ── how much is in flight right now ─────────────────────────────────────────

def nudge() -> None:
    """A pull request was just watched: look soon, as an open page would."""
    global _asked
    _asked = time.monotonic()


def in_flight_count(root=None, *, now: float | None = None) -> int:
    """How many watched pull requests have checks in flight, from disk alone.

    A record says so when it has running checks and has not ended; a watched
    pull request with no record yet counts while its watch is fresh, because
    the first snapshot may still be on its way. No network, never raises."""
    try:
        from . import azure_wake as aw
        if root is None:
            on = {"github": gw.ready(), "azure": aw.ready()}
            if not any(on.values()):
                return 0
        else:
            on = {"github": True, "azure": True}
        watched: dict = {}
        if on["github"]:
            watched.update(gw.read_state(root)["prs"])
        if on["azure"]:
            watched.update({AZURE + k: v for k, v in aw.read_state(root)["prs"].items()})
        now_ts = time.time() if now is None else float(now)
        count = 0
        for key, meta in watched.items():
            row = read(key, root)
            if row is not None:
                if row.get("state") not in ENDED and tally(row.get("runs") or {}).get("running", 0) > 0:
                    count += 1
                continue
            try:
                since = str((meta or {}).get("since") or "").replace("Z", "+00:00")
                since_ts = datetime.fromisoformat(since).timestamp()
            except (TypeError, ValueError):
                continue
            if -60 <= now_ts - since_ts <= FRESH_WATCH_SEC:
                count += 1
        return count
    except Exception:  # noqa: BLE001 - a count for the page never breaks the page
        return 0


# ── what the page shows ─────────────────────────────────────────────────────

def _rows(root=None) -> list:
    base = Path(root or gw._DATA_ROOT)
    rows = []
    for path in sorted(base.glob("github/life/*.json")) + sorted(base.glob("azure/life/*.json")):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(row, dict) and row.get("key") and isinstance(row.get("entries"), list):
            rows.append(row)
    return rows


def board(root=None) -> dict:
    """Every watched PR and those that ended in the last day, for the chat page.
    Asking marks the page as open, which is what makes ``loop`` look often."""
    global _asked
    _asked = time.monotonic()
    from . import azure_life, azure_wake as aw
    on = {"github": gw.ready(), "azure": aw.ready()}
    if not any(on.values()):
        return {"prs": []}
    watched = (set(gw.read_state(root)["prs"]) if on["github"] else set()) | (
        azure_life.watched(root) if on["azure"] else set())
    recent = (datetime.now(timezone.utc) - timedelta(hours=KEEP_ENDED_H)).strftime("%Y-%m-%dT%H:%M:%SZ")
    shown = {r["key"]: r for r in _rows(root) if on[_source(r["key"])] and (
             r["key"] in watched or (not r.get("dropped") and str(r.get("ended") or "") > recent))}
    prs = []
    for key in sorted(set(watched) | set(shown), key=lambda k: (_source(k) != "github", k)):   # GitHub's first
        row = shown.get(key)
        if row is None:                              # watched, and its host has not spoken of it yet
            prs.append({"key": key, "source": _source(key), "state": "", "entries": [], "total": 0, "broken": 0})
            continue
        prs.append({**{k: row.get(k) for k in ("key", "title", "url", "author", "state", "checked", "error", "ended")},
                    "source": _source(key),
                    "checks": tally(row["runs"]), "entries": row["entries"][-SHOWN_ENTRIES:],
                    "total": len(row["entries"]), "broken": broken_at(row["entries"])})
    return {"prs": prs}


def _source(key: str) -> str:
    return "azure" if key.startswith(AZURE) else "github"
