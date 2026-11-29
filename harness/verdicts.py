"""V1 — THE VERDICT (docs/SPEC_convoy8.md, V1).

A full test-suite run is expensive and, for the same bytes under the same
interpreter and dependencies, should give the same answer. This module records
each run by **tree**, so a re-run of an identical tree can be compared (a
different answer is a flake signal), and a review can see whether this tree was
already judged.

It NEVER lets a release skip its tests; nothing here touches
``packaging/release.py``.

Store: ``<store_dir>/verdicts.sqlite3`` (0600 on POSIX).
CLI: ``python -m harness.verdicts run|show``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

# ── keys ─────────────────────────────────────────────────────────────────────

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS verdicts ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "tree TEXT, env TEXT, sha TEXT, "
    "passed INTEGER, failed INTEGER, skipped INTEGER, errors INTEGER, "
    "failed_ids TEXT, duration_s REAL, at REAL, argv TEXT)"
)


def _git(repo, *args):
    """Run git in `repo`, returning CompletedProcess (text mode)."""
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=True, timeout=30,
    )


def tree_key(repo):
    """The git tree of `repo`, or None if dirty or not a git repo."""
    try:
        status = _git(repo, "status", "--porcelain", "--untracked-files=no")
    except OSError:
        return None
    if status.returncode != 0:
        return None
    if status.stdout.strip():
        return None
    try:
        rev = _git(repo, "rev-parse", "HEAD^{tree}")
    except OSError:
        return None
    if rev.returncode != 0:
        return None
    out = rev.stdout.strip()
    return out or None


def env_key(repo, *, python=None):
    """First 16 hex of sha256(python version + machine + requirements.txt)."""
    version = python if python is not None else sys.version
    try:
        req = (Path(repo) / "requirements.txt").read_bytes()
    except OSError:
        req = b""
    h = hashlib.sha256()
    h.update(str(version).encode("utf-8"))
    h.update(b"\0")
    h.update(str(platform.machine()).encode("utf-8"))
    h.update(b"\0")
    h.update(req)
    return h.hexdigest()[:16]


def default_store_dir():
    """`$AEDELGARD_DATA_DIR/local`, else ``~/.local/share/aedelgard/local``."""
    root = os.environ.get("AEDELGARD_DATA_DIR")
    if root:
        return str(Path(root) / "local")
    return str(Path.home() / ".local" / "share" / "aedelgard" / "local")


# ── parse ────────────────────────────────────────────────────────────────────

_COUNT_RE = re.compile(
    r"(\d+)\s+(passed|failed|skipped|errors?|xfailed|xpassed|warnings|deselected)\b"
)
_IN_RE = re.compile(r"\bin\s+\d+(?:\.\d+)?s\b")

_COUNT_KIND = {
    "passed": "passed",
    "failed": "failed",
    "skipped": "skipped",
    "error": "errors",
    "errors": "errors",
}


def _failed_ids(text):
    ids = []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("FAILED ") or s.startswith("ERROR "):
            rest = s.split(" ", 1)[1]
            node = rest.split(" - ", 1)[0].strip()
            if node:
                ids.append(node)
    return ids


def parse_summary(text):
    """Parse pytest output, or None if no summary line exists."""
    if not isinstance(text, str):
        return None
    summary_line = None
    for line in text.splitlines():
        if not _IN_RE.search(line):
            continue
        if "no tests ran" in line or _COUNT_RE.search(line):
            summary_line = line
    if summary_line is None:
        return None
    counts = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0}
    for m in _COUNT_RE.finditer(summary_line):
        kind = _COUNT_KIND.get(m.group(2))
        if kind is not None:
            counts[kind] = int(m.group(1))
    counts["failed_ids"] = _failed_ids(text)
    return counts


# ── store ────────────────────────────────────────────────────────────────────

def _db_path(store_dir):
    return Path(store_dir) / "verdicts.sqlite3"


def _connect(store_dir):
    p = _db_path(store_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=5)
    conn.execute(_SCHEMA)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return conn


_COLS = ("id", "tree", "env", "sha", "passed", "failed", "skipped", "errors",
         "failed_ids", "duration_s", "at", "argv")


def _row_to_dict(row):
    d = dict(zip(_COLS, row))
    try:
        d["failed_ids"] = json.loads(d["failed_ids"]) if d["failed_ids"] else []
    except (TypeError, ValueError):
        d["failed_ids"] = []
    try:
        d["argv"] = json.loads(d["argv"]) if d["argv"] else []
    except (TypeError, ValueError):
        d["argv"] = []
    return d


_SELECT = ("SELECT " + ", ".join(_COLS) + " FROM verdicts "
           "WHERE tree=? AND env=? ORDER BY id DESC LIMIT 1")


def record(store_dir, *, tree, env, sha, counts, duration_s, argv):
    """Insert a row; return {verdict, previous, changed}."""
    failed_ids = list(counts.get("failed_ids") or [])
    conn = _connect(store_dir)
    try:
        prev_row = conn.execute(_SELECT, (tree, env)).fetchone()
        previous = _row_to_dict(prev_row) if prev_row is not None else None
        cur = conn.execute(
            "INSERT INTO verdicts "
            "(tree, env, sha, passed, failed, skipped, errors, failed_ids, "
            " duration_s, at, argv) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                tree, env, sha,
                int(counts.get("passed", 0)),
                int(counts.get("failed", 0)),
                int(counts.get("skipped", 0)),
                int(counts.get("errors", 0)),
                json.dumps(failed_ids),
                float(duration_s),
                time.time(),
                json.dumps(list(argv)),
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT " + ", ".join(_COLS) + " FROM verdicts WHERE id=?",
            (cur.lastrowid,),
        ).fetchone()
        verdict = _row_to_dict(row)
    finally:
        conn.close()

    changed = previous is not None and (
        any(previous[k] != verdict[k]
            for k in ("passed", "failed", "skipped", "errors"))
        or set(previous["failed_ids"]) != set(failed_ids)
    )
    return {"verdict": verdict, "previous": previous, "changed": bool(changed)}


def lookup(store_dir, tree, env):
    """Latest row for tree+env (failed_ids decoded), or None."""
    if tree is None:
        return None
    conn = _connect(store_dir)
    try:
        row = conn.execute(_SELECT, (tree, env)).fetchone()
    finally:
        conn.close()
    return _row_to_dict(row) if row is not None else None


# ── CLI ──────────────────────────────────────────────────────────────────────

def _commit_sha(repo, tree):
    try:
        rev = _git(repo, "rev-parse", "HEAD")
    except OSError:
        return tree
    if rev.returncode != 0:
        return tree
    return rev.stdout.strip() or tree


def _summary_line(state):
    return (f"{state['passed']} passed, {state['failed']} failed, "
            f"{state['skipped']} skipped")


def _cmd_run(args):
    repo = Path(args.repo).resolve() if args.repo else Path.cwd()
    store = args.store or default_store_dir()
    tree = tree_key(repo)
    env = env_key(repo)

    if args.reuse and tree is not None:
        got = lookup(store, tree, env)
        if got is not None:
            print(f"REUSED verdict {tree[:12]}: {_summary_line(got)}")
            return 0 if (got["failed"] + got["errors"]) == 0 else 1

    pytest_args = list(args.pytest_args)
    if pytest_args and pytest_args[0] == "--":
        pytest_args = pytest_args[1:]

    cmd = [sys.executable, "-m", "pytest", *pytest_args]
    start = time.monotonic()
    proc = subprocess.Popen(
        cmd, cwd=str(repo),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, bufsize=1,
    )
    chunks = []
    assert proc.stdout is not None
    for line in proc.stdout:
        sys.stdout.write(line)
        sys.stdout.flush()
        chunks.append(line)
    proc.stdout.close()
    rc = proc.wait()
    duration_s = time.monotonic() - start
    output = "".join(chunks)

    summary = parse_summary(output)
    if tree is None:
        print("NOT RECORDED (dirty tree)")
    elif summary is not None:
        res = record(store, tree=tree, env=env, sha=_commit_sha(repo, tree),
                     counts=summary, duration_s=duration_s,
                     argv=list(pytest_args))
        verdict = res["verdict"]
        print(f"VERDICT {tree[:12]}: {_summary_line(verdict)}")
        if res["changed"]:
            prev = res["previous"]
            print(f"CHANGED since {int(prev['at'])}: {_summary_line(prev)}")
    return rc


def _cmd_show(args):
    repo = Path(args.repo).resolve() if args.repo else Path.cwd()
    store = args.store or default_store_dir()
    tree = tree_key(repo)
    got = lookup(store, tree, env_key(repo))
    if got is None:
        print("no verdict")
        return 1
    print(f"VERDICT {tree[:12]}: {_summary_line(got)}")
    return 0


def _build_parser():
    parser = argparse.ArgumentParser(prog="harness.verdicts")
    sub = parser.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser("run")
    run.add_argument("--repo")
    run.add_argument("--store")
    run.add_argument("--reuse", action="store_true")
    run.add_argument("pytest_args", nargs=argparse.REMAINDER)
    run.set_defaults(func=_cmd_run)

    show = sub.add_parser("show")
    show.add_argument("--repo")
    show.add_argument("--store")
    show.set_defaults(func=_cmd_show)
    return parser


def main(argv=None):
    parser = _build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
