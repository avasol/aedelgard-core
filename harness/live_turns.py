"""LIVE TURNS: every foreground turn's trail, for the Tower to watch.

A Tower send streams its own events (``/api/chat/events``). Every other turn the
mind takes (a drone or convoy review, a wake, morning, goodnight, a Discord DM,
a job notice) ran with no pipe a person could see, so the chat drew nothing
live for it and the trail only appeared afterwards, in history. This module
keeps a short-lived copy of those turns' events so the Tower can draw them as
they happen (``tower/live_turn_routes.py``, ``static/signal-live-turns.js``).

Agent.respond opens a turn with :func:`begin` and closes it with :func:`end`;
``agent._emit_progress`` hands every event to :func:`publish`, which finds the
turn through a context variable, so no pipe changes shape and approval routing
(which looks at the pipe) is untouched. A turn the Tower already streams is
:func:`claim`-ed and left out. Background turns (Steward, Dreamer, practices)
are not the conversation and are left out too, and so are heartbeats (HIDDEN),
which the sidebar already shows. Nothing here raises.
"""
from __future__ import annotations

import threading
import time
from contextvars import ContextVar

from .background_turns import is_background_channel

KEEP_ENDED_S = 60.0          # an ended turn stays readable this long, so a late page can close it
_current: ContextVar = ContextVar("aedelgard_live_turn", default=None)
_lock = threading.Lock()
_turns: dict = {}            # turn_id -> {"channel", "events", "ended", "t"}
_claimed: set = set()        # turns another surface already streams
# Shown in the sidebar already, so kept out of the chat.
HIDDEN = frozenset({"heartbeat"})


def claim(turn_id) -> None:
    """The Tower streams this turn itself: do not copy it."""
    with _lock:
        _claimed.add(turn_id)
        _turns.pop(turn_id, None)


def begin(turn_id, channel):
    """Make ``turn_id`` the running turn of this context. Returns the reset token."""
    return _current.set((turn_id, channel))


def publish(event) -> None:
    """Copy one progress event to the running turn's trail, if it is watched."""
    try:
        cur = _current.get()
        if not cur or not isinstance(event, dict):
            return
        turn_id, channel = cur
        if is_background_channel(channel) or channel in HIDDEN:
            return
        with _lock:
            if turn_id in _claimed:
                return
            rec = _turns.setdefault(turn_id, {"channel": channel, "events": [],
                                              "ended": False, "t": time.time()})
            rec["events"].append(dict(event))
            rec["t"] = time.time()
    except Exception:
        pass


def end(turn_id, token=None) -> None:
    """The turn is over: mark its trail ended and leave this context."""
    try:
        if token is not None:
            _current.reset(token)
    except Exception:
        pass
    with _lock:
        _claimed.discard(turn_id)
        rec = _turns.get(turn_id)
        if rec is not None:
            rec["ended"] = True
            rec["t"] = time.time()


def _prune(now) -> None:
    for tid in [t for t, r in _turns.items() if r["ended"] and now - r["t"] > KEEP_ENDED_S]:
        _turns.pop(tid, None)


def live() -> list:
    """The turns with a trail that have not ended: [{"turn_id", "channel"}]."""
    with _lock:
        _prune(time.time())
        return [{"turn_id": t, "channel": r["channel"]} for t, r in _turns.items() if not r["ended"]]


def events_since(turn_id, start: int):
    """(events from index ``start`` on, ended?) — or (None, True) for an unknown turn."""
    with _lock:
        rec = _turns.get(turn_id)
        if rec is None:
            return None, True
        return list(rec["events"][start:]), rec["ended"]
