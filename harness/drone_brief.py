"""THE BRIEF (docs/SPEC_drone_brief.md) — a short, structured drone brief as
``key=value`` lines, kept beside the exact bytes the drone received.

Pure and stdlib only: the compose step is a plain function, the record/load step
touches one file under ``<home_dir>/jobs/<job_id>/brief.json``.
The Tower serves the stored record read-only at ``GET /api/drone/brief/<job_id>``.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone

__all__ = ["KEYS", "NEVER_INCLUDED", "compose", "record", "load", "recent"]

# The allow-list, in render order.
KEYS = ("goal", "files", "contract", "avoid", "notes")

# Plain-language facts a brief must never carry.
NEVER_INCLUDED = (
    "private memory (palace, diary, daily logs)",
    "soul and covenant",
    "keys and credentials",
)

_ID_RE = re.compile(r"^[0-9a-f]{12}$")


def compose(brief: dict) -> str:
    """Render a brief dict as ``key=value`` lines in ``KEYS`` order.

    Unknown keys and values spanning more than one line raise ``ValueError``;
    ``goal`` is required and must be a non-empty string.
    """
    if not isinstance(brief, dict):
        raise ValueError(f"brief must be a dict, not {type(brief).__name__}")
    for key in brief:
        if key not in KEYS:
            raise ValueError(f"unknown key: {key}")
    goal = brief.get("goal")
    if not isinstance(goal, str) or not goal:
        raise ValueError("goal is required and must be a non-empty string")

    lines = []
    for key in KEYS:
        if key not in brief:
            continue
        value = brief[key]
        items = value if isinstance(value, list) else [value]
        for item in items:
            if not isinstance(item, str):
                raise ValueError(f"{key} must be a string or a list of strings")
            if "\n" in item or "\r" in item:
                raise ValueError(f"{key} must be a single line")
            if item == "":
                continue
            lines.append(f"{key}={item}")
    return "\n".join(lines)


def record(home_dir, job_id, *, user_text, system_text, tools, sources,
           composed_at=None) -> dict:
    """Keep the exact first message the drone got, with its checksums.

    Writes ``<home_dir>/jobs/<job_id>/brief.json`` (UTF-8, parents created) and
    returns the record as a dict.
    """
    text = user_text
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    tools_json = json.dumps(tools, sort_keys=True, separators=(",", ":"))
    rec = {
        "job_id": job_id,
        "composed_at": composed_at or datetime.now(timezone.utc).isoformat(),
        "text": text,
        "sha256": sha,
        "sha256_short": sha[:12],
        "fixed": {
            "system_sha256": hashlib.sha256(system_text.encode("utf-8")).hexdigest(),
            "tools_sha256": hashlib.sha256(tools_json.encode("utf-8")).hexdigest(),
        },
        "sources": list(sources),
        "never_included": list(NEVER_INCLUDED),
    }
    path = os.path.join(str(home_dir), "jobs", str(job_id), "brief.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(rec, fh)
    return rec


def load(home_dir, job_id):
    """Read a brief record back, or ``None``. Never raises."""
    try:
        if not isinstance(job_id, str) or not _ID_RE.match(job_id):
            return None
        path = os.path.join(str(home_dir), "jobs", job_id, "brief.json")
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def _goal_of(text) -> str:
    """The one-line goal a stored brief shows: its ``goal=`` line, else its
    first non-empty line, capped at 120 characters (cut with ``…``)."""
    if not isinstance(text, str):
        text = ""
    goal = None
    for line in text.split("\n"):
        if line.startswith("goal="):
            goal = line[len("goal="):]
            break
    if goal is None:
        for line in text.split("\n"):
            if line.strip():
                goal = line
                break
    goal = goal or ""
    if len(goal) > 120:
        goal = goal[:119] + "…"
    return goal


def recent(home_dir, limit=20) -> list[dict]:
    """The newest stored briefs under ``<home_dir>/jobs/*/brief.json``.

    Pure and never raises: only directory names matching ``^[0-9a-f]{12}$``
    count (trial jobs and junk are ignored) and unreadable files are skipped.
    Newest first by ``composed_at`` string order; ``limit`` clamped to 1..100.
    Missing directory -> ``[]``.
    """
    try:
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = 20
        limit = max(1, min(limit, 100))
        jobs = os.path.join(str(home_dir), "jobs")
        try:
            names = os.listdir(jobs)
        except Exception:
            return []
        out = []
        for name in names:
            if not isinstance(name, str) or not _ID_RE.match(name):
                continue
            path = os.path.join(jobs, name, "brief.json")
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    rec = json.load(fh)
            except Exception:
                continue
            if not isinstance(rec, dict):
                continue
            out.append({
                "job_id": name,
                "composed_at": rec.get("composed_at") or "",
                "sha256_short": rec.get("sha256_short") or "",
                "goal": _goal_of(rec.get("text")),
            })
        out.sort(key=lambda r: r["composed_at"], reverse=True)
        return out[:limit]
    except Exception:
        return []
