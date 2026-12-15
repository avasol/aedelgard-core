"""The Status page's four routes. All only read.

    GET /api/usage/recent?n=50   the newest calls in the lifetime ledger
                                 (harness/cost_ledger.py), newest first, one row
                                 per API call; n is capped at 200
    GET /api/vitals              when this Tower started and how long ago, the
                                 versions /healthz reports, the install mode, the
                                 threads and messages the agent holds, and the
                                 restarts of the last 7 days (harness/wakings.py), and the
                                  CRLF line-ending rollup of the last 30 days
                                  (harness/line_endings.py) as line_endings_30d
    GET /api/whatsnew/log        the updates this body has applied, newest first,
                                 each with the notes it shipped with
                                 (harness/crier.py; docs/SPEC_quiet_window.md)
    GET /api/status/problems     the newest warnings and errors in the body log,
                                 newest first, read and redacted by the same
                                 harness.edge.log_tail the Edge widget's Logs use

``tower/app.py`` is at its line ceiling, so these live here and
``tower/next_ui.py`` registers them.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from flask import jsonify, request

from harness import cost_ledger, crier, edge, line_endings, wakings

_DEFAULT_N = 50
_MAX_N = 200
_MAX_PROBLEMS = 20
# "13:02:17 [name] WARNING: text" (stdout) or with a date in front (the rotating file).
_PROBLEM = re.compile(r"^((?:\d{4}-\d\d-\d\d )?\d\d:\d\d:\d\d) \[([^\]]*)\] (WARNING|ERROR|CRITICAL): (.*)$")


def _data_root(agent):
    """The body's data folder (the parent of memory/), or None without an agent."""
    mem = getattr(getattr(agent, "memory", None), "memory_dir", None)
    return Path(mem).resolve().parent if isinstance(mem, (str, Path)) else None


def _problems(root) -> list:
    """The newest warnings and errors in the body log, newest first. [] when the
    log is missing or cannot be read."""
    try:
        path = next((p for p in (root / "logs" / "body.log", root / "body.log") if p.is_file()), None)
        if path is None:
            return []
        found = []
        for line in reversed(edge.log_tail(path, "", limit=100_000)["lines"]):
            m = _PROBLEM.match(line["text"])
            if m:
                found.append({"when": m.group(1), "level": m.group(3), "text": f"{m.group(2)}: {m.group(4)}"})
                if len(found) == _MAX_PROBLEMS:
                    break
        return found
    except Exception:
        return []


def register_status(app, agent) -> None:
    started_at = time.time()

    @app.route("/api/usage/recent", methods=["GET"])
    def api_usage_recent():
        try:
            n = int(request.args.get("n", _DEFAULT_N))
        except ValueError:
            n = _DEFAULT_N
        if n <= 0:
            n = _DEFAULT_N
        mem = getattr(getattr(agent, "memory", None), "memory_dir", None)
        calls = cost_ledger.recent(mem, min(n, _MAX_N)) if isinstance(mem, (str, Path)) else []
        resp = jsonify({"calls": calls})
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/api/status/problems", methods=["GET"])
    def api_status_problems():
        root = _data_root(agent)
        resp = jsonify({"problems": _problems(root) if root else []})
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/api/whatsnew/log", methods=["GET"])
    def api_whatsnew_log():
        cfg = getattr(getattr(agent, "memory", None), "config_dir", None)
        resp = jsonify({"updates": crier.update_log(cfg) if isinstance(cfg, (str, Path)) else []})
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.route("/api/vitals", methods=["GET"])
    def api_vitals():
        # The versions are read through /healthz, so the two can never disagree.
        health = app.test_client().get("/healthz").get_json() or {}
        try:
            from harness.testimony import _install_mode
            install = _install_mode()[0]
        except Exception:
            install = "unknown"
        convs = getattr(agent, "conversations", None)
        convs = convs if isinstance(convs, dict) else {}
        root = _data_root(agent)
        boots = wakings.since(root) if root else 0     # this boot is one of them
        # CRLF failures named and breakage prevented, last 30 days; read only.
        line_endings_30d = line_endings.summary(root) if root else None
        resp = jsonify({
            "started_at": started_at,
            "uptime_s": max(0, int(time.time() - started_at)),
            "mind": health.get("mind", ""),
            "shell": health.get("shell", ""),
            "install": install,
            "threads": len(convs),
            "messages": sum(len(m) for m in convs.values()),
            "restarts_7d": boots - 1 if boots else None,
            "line_endings_30d": line_endings_30d,
        })
        resp.headers["Cache-Control"] = "no-store"
        return resp
