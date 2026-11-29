"""THE TIDE, T1 — a pure snapshot of drone work (docs/SPEC_tide.md §T1.3).

Nothing here calls a model or invents a percentage: every number comes from the
body's own clocks and job records. ``snapshot`` is pure; ``read`` only reads the
running-ledger and completion-marker directories and never raises.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone

log = logging.getLogger(__name__)

__all__ = ["snapshot", "read"]

_STALL_DEFAULT = 900.0      # 15 min, above the 600 s test-run timeout
_DEADLINE_DEFAULT = 2700.0
_LINGER_DEFAULT = 900.0

_RUNNING = "running"
_STALLED = "stalled"
_FINISHED = "finished"
_REVIEWING = "reviewing"
_DONE = "done"
_ACTIVE = (_RUNNING, _STALLED)

_MISSING_DT = datetime.min.replace(tzinfo=timezone.utc)


def _now(now=None):
    return now if now is not None else datetime.now(timezone.utc)


def _parse(value):
    """An aware UTC datetime from an ISO string, or None when unparseable."""
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _number(arg, env_name, default):
    """An argument, else the environment variable, else the default."""
    if arg is not None:
        try:
            return float(arg)
        except (TypeError, ValueError):
            pass
    if env_name:
        raw = os.environ.get(env_name)
        if raw is not None:
            try:
                return float(raw)
            except (TypeError, ValueError):
                pass
    return default


def _seconds(delta):
    """Whole seconds (int); a truncating conversion is fine for our clocks."""
    return int(delta.total_seconds())


def _running_lane(entry, now, stall_s):
    started = _parse(entry.get("started_at"))
    activity = _parse(entry.get("last_activity_at"))
    anchor = activity if activity is not None else started
    silent = _seconds(now - anchor) if anchor is not None else None
    elapsed = _seconds(now - started) if started is not None else None
    state = _STALLED if (silent is not None and silent > stall_s) else _RUNNING
    steps = entry.get("steps")
    return {
        "id": entry.get("id"),
        "convoy": entry.get("convoy"),
        "task": entry.get("task"),
        "state": state,
        "verdict": None,
        "steps": 0 if steps is None else steps,
        "max_steps": entry.get("max_steps"),
        "usd": entry.get("usd"),
        "started_at": entry.get("started_at"),
        "ended_at": None,
        "last_activity_at": entry.get("last_activity_at"),
        "elapsed_s": elapsed,
        "silent_s": silent,
        "last_tool": entry.get("last_tool"),
    }


def _marker_state(where, phase):
    if where == "delivered" or phase in ("completed", "waiting_user"):
        return _DONE
    if phase == "reviewing":
        return _REVIEWING
    return _FINISHED


def _marker_lane(entry, where, phase):
    started = _parse(entry.get("started_at"))
    ended = _parse(entry.get("ended_at"))
    if started is not None and ended is not None:
        elapsed = _seconds(ended - started)
    else:
        elapsed = None
    steps = entry.get("steps")
    return {
        "id": entry.get("id"),
        "convoy": entry.get("convoy"),
        "task": entry.get("task"),
        "state": _marker_state(where, phase),
        "verdict": entry.get("verdict"),
        "steps": 0 if steps is None else steps,
        "max_steps": entry.get("max_steps"),
        "usd": entry.get("usd"),
        "started_at": entry.get("started_at"),
        "ended_at": entry.get("ended_at"),
        "last_activity_at": entry.get("last_activity_at"),
        "elapsed_s": elapsed,
        "silent_s": None,
        "last_tool": entry.get("last_tool"),
    }


def _start_key(lane):
    dt = _parse(lane.get("started_at"))
    return (dt is None, dt if dt is not None else _MISSING_DT)


def _group_sort_key(group):
    """Active groups first (input order kept), then finished newest-ended first."""
    lanes = group["lanes"]
    if any(lane["state"] in _ACTIVE for lane in lanes):
        return (0, 0.0)
    latest_end = None
    for lane in lanes:
        ended = _parse(lane.get("ended_at"))
        if ended is not None and (latest_end is None or ended > latest_end):
            latest_end = ended
    stamp = latest_end.timestamp() if latest_end is not None else float("-inf")
    return (1, -stamp)


def _finish_group(group, now, deadline_s):
    lanes = group["lanes"]
    lanes.sort(key=_start_key)
    counts = {"running": 0, "stalled": 0, "finished": 0, "reviewing": 0, "done": 0}
    for lane in lanes:
        if lane["state"] in counts:
            counts[lane["state"]] += 1

    earliest = None
    earliest_raw = None
    earliest_end = None
    earliest_end_raw = None
    latest_end = None
    for lane in lanes:
        s = _parse(lane.get("started_at"))
        if s is not None and (earliest is None or s < earliest):
            earliest, earliest_raw = s, lane.get("started_at")
        e = _parse(lane.get("ended_at"))
        if e is not None and (earliest_end is None or e < earliest_end):
            earliest_end, earliest_end_raw = e, lane.get("ended_at")
        if e is not None and (latest_end is None or e > latest_end):
            latest_end = e

    active = any(lane["state"] in _ACTIVE for lane in lanes)
    convoy = group["convoy"]
    hold_ends_at = None
    if convoy is not None and active and earliest_end is not None:
        hold_ends_at = (earliest_end + _delta(deadline_s)).isoformat()

    if convoy is None:
        lane = lanes[0]
        step = f"step {lane['steps']}"
        if lane["max_steps"] is not None:
            step += f"/{lane['max_steps']}"
        summary = f"{lane['id']} · {lane['state']} · {step}"
    else:
        total = len(lanes)
        done = counts["finished"] + counts["reviewing"] + counts["done"]
        summary = f"Convoy {convoy} · {done} of {total} finished"
        if counts["stalled"] > 0:
            summary += f" · {counts['stalled']} stalled"
        if counts["reviewing"] > 0:
            summary += f" · {counts['reviewing']} under review"

    elapsed = None
    if earliest is not None:
        if active:
            elapsed = _seconds(now - earliest)
        elif latest_end is not None:
            elapsed = max(0, _seconds(latest_end - earliest))
    return {
        "convoy": convoy,
        "lanes": lanes,
        "counts": counts,
        "total": len(lanes),
        "started_at": earliest_raw,
        "elapsed_s": elapsed,
        "first_ended_at": earliest_end_raw,
        "hold_ends_at": hold_ends_at,
        "summary": summary,
    }


def _delta(seconds):
    from datetime import timedelta
    return timedelta(seconds=seconds)


def snapshot(running, markers, *, now, stall_s=None, deadline_s=None,
             linger_s=None, phases=None):
    """The TIDE snapshot for one moment. ``now`` must be an aware datetime."""
    now = _now(now)
    stall_s = _number(stall_s, "AEDELGARD_DRONE_STALL_S", _STALL_DEFAULT)
    deadline_s = _number(deadline_s, "AEDELGARD_CONVOY_DEADLINE_S", _DEADLINE_DEFAULT)
    linger = _number(linger_s, None, _LINGER_DEFAULT)
    phases = phases or {}

    entries = [e for e in (running or []) if isinstance(e, dict)]
    running_lanes = [_running_lane(e, now, stall_s) for e in entries]
    # Solo jobs (convoy=None) are independent of one another: a live solo job must
    # never keep an expired solo job pinned past its linger window.  Only named
    # convoys get the sibling-visibility behaviour.
    active_convoys = {
        l["convoy"] for l in running_lanes
        if l["state"] in _ACTIVE and l["convoy"] is not None
    }

    marker_ids = set()
    marker_lanes = []
    for item in markers or []:
        if not isinstance(item, (tuple, list)) or len(item) != 2:
            continue
        m, where = item
        if not isinstance(m, dict):
            continue
        mid = m.get("id")
        marker_ids.add(mid)
        phase = phases.get(mid)
        if _marker_state(where, phase) == _DONE:
            ended = _parse(m.get("ended_at"))
            lingering = ended is not None and _seconds(now - ended) <= linger
            if not lingering and m.get("convoy") not in active_convoys:
                continue
        marker_lanes.append(_marker_lane(m, where, phase))

    lanes = [l for l in running_lanes if l["id"] not in marker_ids] + marker_lanes

    groups = []
    by_convoy = {}
    for lane in lanes:
        convoy = lane["convoy"]
        if convoy is None:
            groups.append({"convoy": None, "lanes": [lane]})
        else:
            group = by_convoy.get(convoy)
            if group is None:
                group = {"convoy": convoy, "lanes": []}
                by_convoy[convoy] = group
                groups.append(group)
            group["lanes"].append(lane)

    built = [_finish_group(g, now, deadline_s) for g in groups]
    built.sort(key=_group_sort_key)

    at_work = sum(1 for l in lanes if l["state"] in _ACTIVE)
    stalled = sum(1 for l in lanes if l["state"] == _STALLED)
    return {
        "now": now.isoformat(),
        "at_work": at_work,
        "stalled": stalled,
        "stall_s": stall_s,
        "deadline_s": deadline_s,
        "groups": built,
    }


def _read_dir(directory):
    out = []
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return out
    for name in names:
        if not name.endswith(".json"):
            continue
        path = os.path.join(directory, name)
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                obj = json.load(fh)
        except Exception:
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def read(data_root, *, now=None, phases=None, stall_s=None, deadline_s=None,
         linger_s=None):
    """Read the ledger + markers on disk and return a snapshot. Never raises."""
    try:
        now = _now(now)
        root = os.path.join(str(data_root), "drone")
        running = _read_dir(os.path.join(root, "running"))
        markers = []
        for sub, where in (("", "done"), ("inflight", "inflight"),
                           ("delivered", "delivered")):
            directory = os.path.join(root, "done", sub) if sub else os.path.join(root, "done")
            for entry in _read_dir(directory):
                markers.append((entry, where))
        return snapshot(running, markers, now=now, phases=phases, stall_s=stall_s,
                        deadline_s=deadline_s, linger_s=linger_s)
    except Exception as exc:
        log.warning("Drone tide read failed: %s", exc)
        return snapshot([], [], now=_now(now), phases=phases, stall_s=stall_s,
                        deadline_s=deadline_s, linger_s=linger_s)
