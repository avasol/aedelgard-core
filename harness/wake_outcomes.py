"""WAKE OUTCOMES: every wake ends in one logged line. Never raises.

A wake is a turn the mind did not start for a person: the heartbeat, a kin
letter, a GitHub event, a practice, a drone's report. Each one ends in one of

    acted     the mind used at least one tool in that turn
    reported  it spoke to the person without using a tool
    silent    it answered [SILENT]; whatever follows the sentinel is its reason
    failed    the turn errored or timed out
    capped    the source's spend cap stopped it before any model call
    logged    a rule said "only log it", so no model was asked

with a short reason. One JSON line per wake under <data_root>/wakes/, one file
per UTC day, read by the Tower (GET /api/wakes) and the activity rail. Like the
cascade it never enters the prompt: zero tokens.
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger("aedelgard.wake_outcomes")

OUTCOMES = ("acted", "reported", "silent", "failed", "capped", "logged")
REASON_MAX = 240
_LOCK = threading.Lock()


def _dir(data_root) -> Path:
    return Path(data_root) / "wakes"


def _short(text, cap=REASON_MAX) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= cap else text[:cap - 1] + "…"


def record(data_root, channel: str, outcome: str, reason: str = "", *,
           tools=(), what: str = "") -> dict | None:
    """Append one outcome. ``what`` says what woke the mind, ``reason`` why it
    ended as it did. Returns the row, or None when it could not be written."""
    if data_root is None or outcome not in OUTCOMES:
        return None
    now = datetime.now(timezone.utc)
    row = {"ts": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "channel": str(channel or "?"),
           "outcome": outcome, "reason": _short(reason), "what": _short(what),
           "tools": sorted({str(t) for t in tools or ()})[:12]}
    try:
        d = _dir(data_root)
        d.mkdir(parents=True, exist_ok=True)
        with _LOCK, open(d / f"{row['ts'][:10]}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row
    except Exception as e:  # noqa: BLE001 - a wake never fails because its log did
        log.warning(f"wake outcome not logged: {e}")
        return None


def recent(data_root, limit: int = 20, channel: str | None = None, days: int = 7) -> list:
    """The newest outcomes first, from the last ``days`` day files."""
    out: list = []
    if data_root is None:
        return out
    today = datetime.now(timezone.utc).date()
    for back in range(days):
        path = _dir(data_root) / f"{(today - timedelta(days=back)).isoformat()}.jsonl"
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and (channel is None or row.get("channel") == channel):
                out.append(row)
                if len(out) >= limit:
                    return out
    return out


def tools_since(memory_dir, channel: str, since_iso: str) -> list:
    """Tool names the cascade ledger filed on ``channel`` at or after ``since_iso``."""
    names: list = []
    day = since_iso[:10]
    today = datetime.now(timezone.utc).date().isoformat()
    for d in sorted({day, today}):
        try:
            lines = (Path(memory_dir) / "cascade" / f"{d}.jsonl").read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if (isinstance(row, dict) and row.get("channel") == channel
                    and str(row.get("ts") or "") >= since_iso and row.get("tool")):
                names.append(str(row["tool"]))
    return names


def now_iso() -> str:
    """The moment a wake starts, comparable with the cascade's ``ts``."""
    return datetime.now(timezone.utc).isoformat()
