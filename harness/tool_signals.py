"""WHAT A TOOL CALL IS, BEFORE IT RUNS — read from its input, never asked of a model.

Two kinds of call say something the bar can show while they run:

  a wait     run_shell whose command is, or contains, a timer. ``exact`` when
             every segment is a wait of a known length, ``at_least`` when known
             waits stand beside other work, ``open`` when it waits on a
             condition or for a length the command line does not state. The
             shell's own kill budget rides along, which is always exact.
  a palace   which act it is and which wing and room it names; when it ends,
  act        whether it worked and, for a search, how many drawers came back
             from which rooms. No drawer text and no query is carried.

``started`` returns the fields to add to the tool_start event and remembers the
call, so a page that was not listening can still be told (the pulse reads
``current``). ``finished`` returns the fields for tool_done. ``clear`` forgets.
"""
from __future__ import annotations

import math
import re
import threading
import time

from .safety import _split_unquoted, _wrapper_payload

_UNIT = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
_SLEEP = re.compile(r"(?i)^(?:sudo\s+)?sleep((?:\s+\d+(?:\.\d+)?[smhd]?)+)$")
_PS_SLEEP = re.compile(r"(?i)^(?:start-sleep|sleep)\s+(?:-(s|seconds|m|milliseconds)\s+)?(\d+(?:\.\d+)?)$")
_WIN_TIMEOUT = re.compile(r"(?i)^timeout(?:\.exe)?\s+/t\s+(\d+)(?:\s+/nobreak)?(?:\s*>\s*\S+)?$")
_PY_SLEEP = re.compile(r"\btime\.sleep\(\s*(\d+(?:\.\d+)?)\s*\)")
_ANY_SLEEP = re.compile(r"(?i)(?:^|[\s;&|(])(?:sleep|start-sleep)\b")
_LOOP = re.compile(r"(?i)^(?:do\s+)?(?:while|until|for)\b")
_OPEN = re.compile(r"(?i)^(?:wait|wait-process|wait-job|wait-event)\b")

_PALACE_ACTS = {
    "palace_search": "search", "palace_add_drawer": "add", "palace_supersede_drawer": "supersede",
    "palace_retire_drawer": "retire", "palace_kg_add": "link", "palace_kg_invalidate": "unlink",
    "palace_kg_query": "graph", "palace_kg_timeline": "graph", "palace_diary_write": "diary_write",
    "palace_diary_read": "diary_read", "palace_wake_up": "wake", "palace_taxonomy": "survey",
}
_HIT = re.compile(r"(?m)^### \d+\. (.+?) / (.+?) / hall=")


def _segment_wait(seg: str):
    """(seconds, known) for one segment that is a wait; None when it is not one."""
    m = _SLEEP.match(seg)
    if m:
        return sum(float(p[:-1]) * _UNIT[p[-1]] if p[-1].isalpha() else float(p) for p in m.group(1).split()), True
    m = _PS_SLEEP.match(seg)
    if m:
        return float(m.group(2)) / (1000 if (m.group(1) or "").lower().startswith("m") else 1), True
    m = _WIN_TIMEOUT.match(seg)
    if m:
        return float(m.group(1)), True
    if _OPEN.match(seg) or (_ANY_SLEEP.search(" " + seg) and re.match(r"(?i)^(?:sudo\s+)?(?:sleep|start-sleep)\b", seg)):
        return 0.0, False                      # a wait whose length the command line does not state
    return None


def wait_of(command) -> dict | None:
    """The wait a command line holds: {"kind", "seconds"} or None."""
    if not isinstance(command, str) or not command.strip():
        return None
    inner = _wrapper_payload(command.strip())
    if inner:
        return wait_of(inner)
    segs = [s.strip() for s in _split_unquoted(command) if s.strip()]
    if any(_LOOP.match(s) for s in segs) and _ANY_SLEEP.search(command):
        return {"kind": "open", "seconds": None}
    known, waits, unknown = 0.0, 0, False
    for seg in segs:
        got = _segment_wait(seg)
        if got is None:
            m = _PY_SLEEP.search(seg)
            if m:
                known += float(m.group(1))     # the program does more than sleep: a lower bound
            continue
        waits += 1
        known += got[0]
        unknown = unknown or not got[1]
    if unknown:
        return {"kind": "open", "seconds": None}
    if not known:
        return None
    return {"kind": "exact" if waits == len(segs) else "at_least", "seconds": round(known, 3)}


def _budget(tool_input) -> int:
    from .tools import _shell_timeout
    return _shell_timeout((tool_input or {}).get("timeout"))


def _explicit_budget(tool_input) -> int | None:
    """The budget an explicit numeric ``timeout`` names, or None when unstated."""
    if not isinstance(tool_input, dict) or "timeout" not in tool_input:
        return None
    raw = tool_input["timeout"]
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = float(raw.strip() if isinstance(raw, str) else raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    return _budget(tool_input)


def signal_of(name, tool_input) -> dict:
    """The fields a tool_start event gains: {"wait": …}, {"palace": …} or {}."""
    tool_input = tool_input if isinstance(tool_input, dict) else {}
    if name == "run_shell":
        wait = wait_of(tool_input.get("command"))
        if wait:
            return {"wait": {**wait, "budget": _budget(tool_input)}}
        budget = _explicit_budget(tool_input)
        if budget is not None:
            return {"wait": {"kind": "budget", "seconds": None, "budget": budget}}
        return {}
    act = _PALACE_ACTS.get(name)
    if act:
        place = {k: tool_input[k] for k in ("wing", "room") if isinstance(tool_input.get(k), str) and tool_input[k]}
        if act == "add":
            if "wing" not in place:  # omitted: palace.add_drawer files to the heading's wing
                try:
                    from .compass import active_wing
                    place["wing"] = active_wing() or "agent"
                except Exception:
                    place["wing"] = "agent"
        return {"palace": {"act": act, **place}}
    return {}


def outcome_of(name, result) -> dict:
    """The fields a tool_done event gains for a palace act."""
    act = _PALACE_ACTS.get(name)
    if not act:
        return {}
    text = result if isinstance(result, str) else ""
    out = {"act": act, "ok": not text.startswith(("[palace", "Error", "[error", "[BLOCKED"))}
    if act == "search":
        rooms: dict = {}
        for wing, room in _HIT.findall(text):
            rooms[(wing, room)] = rooms.get((wing, room), 0) + 1
        out["hits"] = sum(rooms.values())
        out["rooms"] = [{"wing": w, "room": r, "n": n} for (w, r), n in rooms.items()]
    return {"palace": out}


# ── the call in hand, for a page that was not listening ──────────────────────

_lock = threading.Lock()
_current: dict | None = None


def started(tool_id, name, tool_input) -> dict:
    global _current
    try:
        fields = signal_of(name, tool_input)
    except Exception:
        fields = {}
    with _lock:
        _current = {"id": tool_id, "name": name, "started": time.time(), **fields} if fields else None
    return fields


def finished(tool_id, name, result) -> dict:
    clear(tool_id)
    try:
        return outcome_of(name, result)
    except Exception:
        return {}


def clear(tool_id=None) -> None:
    global _current
    with _lock:
        if tool_id is None or (_current and _current.get("id") == tool_id):
            _current = None


def current() -> dict | None:
    """The call in hand with the moment it was read, or None."""
    with _lock:
        return {**_current, "at": time.time()} if _current else None
