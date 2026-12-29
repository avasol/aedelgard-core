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

The status report's own limits, Brain and Mind lines live here too, along with
the reply the /rollover command speaks: ``tower/app.py`` is at its line ceiling
and only delegates to these.

``tower/app.py`` is at its line ceiling, so these live here and
``tower/next_ui.py`` registers them.
"""
from __future__ import annotations

import os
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


def status_limits(agent) -> dict:
    """The live thresholds the status board speaks of, as plain numbers.

    One source for both the prose (the Brain line) and the structured
    /api/status payload, so a panel and the chat report can never disagree.
    Every field is defensive: a status surface must not crash.
    """
    out = {"history_token_budget": None, "rollover_max_tokens": 0,
           "rollover_min_tokens": None, "spill_threshold_chars": None}
    try:
        budget = getattr(agent, "history_token_budget", None)
        if isinstance(budget, int) and budget > 0:
            out["history_token_budget"] = budget
    except Exception:
        pass
    try:
        from harness import rollover as _rollover
        out["rollover_min_tokens"] = int(_rollover.MIN_TOKENS)
        # MAX_TOKENS defaults to 150k, so it only speaks when the operator set
        # it: unset means "no warm-cache cap", which is 0 here.
        out["rollover_max_tokens"] = (int(_rollover.MAX_TOKENS)
                                      if os.environ.get("AEDELGARD_ROLLOVER_MAX_TOKENS") else 0)
    except Exception:
        pass
    try:
        from harness import spill
        if not spill._disabled():
            caching = getattr(getattr(agent, "provider", None), "caching", None)
            out["spill_threshold_chars"] = spill._threshold(spill.threshold_for(caching))
    except Exception:
        pass
    return out


def brain_lines(agent) -> list:
    """The Brain line, with the live rollover and spill limits it speaks of.

    [] when even the model name cannot be read — a status surface must not
    crash, and the line's prose must match ``status_limits`` exactly.
    """
    try:
        model = str(getattr(agent, "model", "?"))
        prov = getattr(getattr(agent, "provider", None), "name", None) or "anthropic"
        line = f"**Brain:** `{model}` \u00b7 provider `{prov}`"
        ctx_max = int(getattr(agent, "context_window", 0) or 0)
        if ctx_max:
            line += f" \u00b7 context window **{ctx_max:,}** tok"
        budget = getattr(agent, "history_token_budget", None)
        if isinstance(budget, int) and budget > 0:
            line += f" \u00b7 history budget **{budget:,}** tok"
        lim = status_limits(agent)
        rmax = lim.get("rollover_max_tokens") or 0
        rmin = lim.get("rollover_min_tokens")
        if rmax:
            line += f" \u00b7 rollover above **{rmax:,}** tok"
        else:
            line += " \u00b7 rollover **cold only** (no token cap)"
        if isinstance(rmin, int) and rmin > 0:
            line += f" (min **{rmin:,}** tok)"
        spill_chars = lim.get("spill_threshold_chars")
        if spill_chars is None:
            line += " \u00b7 spill **off**"
        else:
            line += f" \u00b7 spill over **{int(spill_chars):,}** chars"
        return [line]
    except Exception:
        return []


def mind_lines(agent) -> list:
    """The Mind line: the skills held and the live threads with their messages."""
    try:
        mm = getattr(agent, "memory", None)
        sd = getattr(mm, "skills_dir", None)
        n_skills = len(list(Path(str(sd)).glob("*.md"))) if sd and Path(str(sd)).is_dir() else 0
        convs = getattr(agent, "conversations", {}) or {}
        msgs = sum(len(v) for v in convs.values())
        return [f"**Mind:** skills `{n_skills}` \u00b7 live threads `{len(convs)}` ({msgs} msgs held)"]
    except Exception:
        return []


def rollover_reply(agent, channel) -> str:
    """Roll this thread over in place (harness/rollover.py): the older exchanges
    are archived behind a carry block and the live list keeps its identity, so
    the chat window never loses its place."""
    if agent is None:
        return "This body has no brain yet."
    force = getattr(agent, "force_rollover", None)
    if not callable(force):
        return "This brain cannot roll over yet."
    try:
        info = force(channel) or {}
    except Exception as e:
        return f"Rollover failed \u2014 {e}"
    carried = info.get("carried_exchanges") if isinstance(info, dict) else None
    if isinstance(carried, int) and carried > 0:
        return (f"Thread rolled over \u2014 {carried} exchange"
                f"{'' if carried == 1 else 's'} carried; "
                "the older history is archived, not lost.")
    return "Thread rolled over \u2014 the older history is archived, not lost."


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
