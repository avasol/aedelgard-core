"""THE STATUS BOARD (docs/SPEC_status_board.md) — pure builders for /status.

No I/O, no globals: every function takes its inputs and returns strings, so the
Tower (and the tests) can render the board from any source of truth.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, time

_SYSTEM_TAG_RE = re.compile(r"\[SYSTEM:(?:WAKE|HEARTBEAT):([^\]]+)\]")

_WEEKDAYS = 5  # Mon-Fri


def body_mode(environ) -> str:
    """\"server\" iff AEDELGARD_MODE is (trimmed, lower) \"server\", else \"desktop\"."""
    if str(environ.get("AEDELGARD_MODE", "")).strip().lower() == "server":
        return "server"
    return "desktop"


def mode_line(environ) -> str:
    """The `**Mode:**` line, naming (never obeying) an unknown AEDELGARD_MODE."""
    raw = str(environ.get("AEDELGARD_MODE", "")).strip()
    line = f"**Mode:** `{body_mode(environ)}`"
    if raw and raw.lower() not in ("server", "desktop"):
        line += f" · ⚠ unknown AEDELGARD_MODE `{raw}` ignored"
    return line


def topic(prompt) -> str | None:
    """The TAG of a [SYSTEM:WAKE|HEARTBEAT:TAG] prompt, else a short prompt head."""
    if not prompt:
        return None
    text = str(prompt).strip()
    if not text:
        return None
    m = _SYSTEM_TAG_RE.search(text)
    if m:
        return m.group(1).strip()
    if len(text) > 40:
        return text[:40] + "…"
    return text


def drone_line(state) -> str:
    """The `**🛠 Drone:**` line: selection, key, qualification, Bell counts."""
    selected = (state or {}).get("selected")
    if not selected:
        return "**🛠 Drone:** none selected — choose one with `/drone`"
    line = (f"**🛠 Drone:** `{selected.get('model')}` · {selected.get('source')}"
            + (" · ✅ keyed" if state.get("keyed") else " · ⚠ no key")
            + (" · ✅ qualified" if state.get("qualified")
               else " · ⚠ not qualified — `/drone setup`"))
    if state.get("health") == "retired":
        line += " · ⚠ retired by Aedelsten"
    if not (state.get("sandbox") or {}).get("available"):
        line += " · ⚠ sandbox unavailable"
    line += f" · running {state.get('running', 0)} · waiting {state.get('waiting', 0)}"
    return line


def _hhmm(dt: datetime) -> str:
    return dt.strftime("%H:%M")


def _next_tick(started_at, interval_min: int, now: datetime):
    """started_at + k·interval, the first strictly after ``now`` (or None)."""
    if started_at is None:
        return None
    interval = max(1, int(interval_min or 1)) * 60
    elapsed = now.timestamp() - float(started_at)
    k = int(elapsed // interval) + 1
    return datetime.fromtimestamp(float(started_at) + k * interval, now.tzinfo)


def _routine_enabled(routines, name: str) -> bool:
    """True unless ``routines[name]`` is an explicit bool False.

    Mirrors harness/routine_switches.py: a missing file, a non-dict, a missing
    key or a non-bool value all mean the routine is on.
    """
    if not isinstance(routines, dict):
        return True
    value = routines.get(name, True)
    return value if isinstance(value, bool) else True


def _next_routine(now: datetime, morning: time, routines=None):
    """The sooner enabled routine — morning (Mon-Fri) or goodnight (21:00) — after now.

    ``routines`` is the switch map from routine_switches.load(); routines whose
    switch is off are not candidates, and both off renders as "off".
    """
    goodnight = time(21, 0)
    enabled = {label: _routine_enabled(routines, label)
               for label in ("morning", "goodnight")}
    if not any(enabled.values()):
        return "**🌅 Next routine:** off"
    best = None
    for offset in range(0, 8):
        day = now.date() + timedelta(days=offset)
        for label, when in (("morning", morning), ("goodnight", goodnight)):
            if not enabled[label]:
                continue
            if label == "morning" and day.weekday() >= _WEEKDAYS:
                continue
            target = datetime.combine(day, when).replace(tzinfo=now.tzinfo)
            if target > now and (best is None or target < best[1]):
                best = (label, target)
    if best is None:
        return None
    label, target = best
    delta = target - now
    minutes = int(delta.total_seconds() // 60)
    return f"**🌅 Next routine:** `{label}` at {_hhmm(target)} (in {minutes // 60}h {minutes % 60:02d}m)"


def rhythm_lines(sched, now: datetime, morning: time) -> list[str]:
    """Wake, heartbeat and next-routine lines for the board."""
    sched = sched or {}

    wake = "**⏰ Wake:** none armed"
    if sched.get("pending_wake"):
        wake = "**⏰ Wake:** armed"
        wake_topic = sched.get("pending_wake_topic")
        if wake_topic:
            wake += f" — `{wake_topic}`"

    if sched.get("heartbeat_enabled"):
        hb = f"**💓 Heartbeat:** on · every {sched.get('heartbeat_interval')}m"
        nxt = sched.get("heartbeat_next_in")   # the loop's own clock; first_delay-aware
        tick = (now + timedelta(seconds=nxt) if isinstance(nxt, (int, float))
                else _next_tick(sched.get("heartbeat_started_at"),
                                sched.get("heartbeat_interval"), now))
        if tick is not None:
            hb += f" · next {_hhmm(tick)}"
        if sched.get("heartbeat_topic"):
            hb += f" · `{sched['heartbeat_topic']}`"
    else:
        hb = "**💓 Heartbeat:** off"

    routine = _next_routine(now, morning, sched.get("routines"))
    lines = [wake, hb]
    if routine is not None:
        lines.append(routine)
    return lines
