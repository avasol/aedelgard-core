"""THE PULSE FROM THE TOWER — one snapshot, one stream, read from the Tower itself.

The body watches seven sources, each at its own pace (docs/SPEC_signal_convoy.md
§2), plus the approvals ledger — a live feed read every second
(docs/SPEC_omnichannel_approvals.md §4). Every source is read **through the
endpoint that already serves it** — an in-process ``app.test_client().get(...)``
— never by calling the view function or the harness behind it, so the pulse can
never disagree with the page it feeds. A source that answers badly raises inside
its read, and ``harness.pulse`` names it in the snapshot's ``_errors`` instead of
guessing a value.

Two routes, GET only:

    GET /api/pulse          the full snapshot as JSON
    GET /api/pulse/events   the same pulse as Server-Sent Events, speaking only
                            on change (the tide's clock is declared volatile)

Deliberate boundaries:
    - ``tower/app.py`` is at its line ceiling: this module owns the routes and
      ``register_next_ui`` calls ``register_pulse`` exactly once.
    - The Pulse itself stays pure (``harness/pulse.py``); Flask, the client and
      the lock live here.
    - A lock guards every ``snapshot()``, so two open streams never read a
      source at the same moment.
"""

from __future__ import annotations

import threading
import time

from flask import Response, jsonify, stream_with_context

from harness import tool_signals
from harness.pulse import Pulse, frames

# name -> (path of the endpoint that serves it, seconds between reads)
SOURCES = {
    "activity": ("/api/activity", 1.0),
    "tide": ("/api/drone/tide", 5.0),
    "drone": ("/api/drone", 5.0),
    "readiness": ("/api/readiness", 20.0),
    "shadow": ("/api/sync/shadow", 30.0),
    "palace": ("/api/palace-stats", 120.0),
}

# The newest mission event is read from the events feed, not from a single
# endpoint's payload: its value is one entry of that feed's list.
EVENTS_PATH = "/api/mission/events"
EVENT_INTERVAL = 15.0

# The approvals ledger is a LIVE FEED, not an endpoint value: a gate can be
# asked, delivered or settled on another device at any moment, so the pulse
# reads it every second (docs/SPEC_omnichannel_approvals.md §4).
APPROVALS_PATH = "/api/approvals?include_closed=1"
APPROVALS_INTERVAL = 1.0

# Jev's trail rides beside the counted sources too, slowly: a verdict given in a
# heartbeat, a drone or another channel reaches the page's activity rail
# (signal-rail.js) without a reload. The light read skips the calibration.
ADJUDICATOR_PATH = "/api/adjudicator?light=1"
ADJUDICATOR_INTERVAL = 30.0

# How each wake ended (harness/wake_outcomes.py) rides beside them too: the rail
# shows a GitHub wake as one row with what arrived and how it ended.
WAKES_PATH = "/api/wakes?limit=12"
WAKES_INTERVAL = 10.0

# The watched pull requests as GitHub reports them (harness/pr_life.py), for the
# strip over the conversation (signal-prs.js). A local file read, so it is quick.
PRS_PATH = "/api/github/life"
PRS_INTERVAL = 3.0

# The tide carries the moment it was read; the stream must not speak for it.
# So does the call in hand (harness/tool_signals.py): a wait or a palace act, read in-process.
VOLATILE = {"tide": ("now",), "now": ("at",)}


class _LockedPulse(Pulse):
    """A Pulse whose snapshot is serialised — two streams, one read at a time.

    ``live`` feeds ride beside the counted sources: they are read at their own
    pace (``snapshot`` paces every entry of ``_sources``), but they are not part
    of ``intervals`` — that table keeps naming exactly the endpoint values this
    body watches (docs/SPEC_signal_convoy.md §2). The approvals ledger is such a
    feed: it is news the instant a human answers, not an endpoint's value.
    """

    def __init__(self, sources, live=None, clock=time.monotonic):
        super().__init__(sources, clock=clock)
        self._sources.update(live or {})   # paced by snapshot(), not counted above
        self._lock = threading.Lock()

    def snapshot(self) -> dict:
        with self._lock:
            return super().snapshot()


def _endpoint_json(app, path: str):
    """Ask the Tower's own endpoint for its JSON; raise if it cannot answer."""
    resp = app.test_client().get(path)
    if resp.status_code != 200 or not resp.is_json:
        raise RuntimeError(f"{path} answered {resp.status_code}")
    return resp.get_json()


def _endpoint_reader(app, path: str):
    """A source read: whatever that endpoint says, right now."""
    def read():
        return _endpoint_json(app, path)
    return read


def _newest_event(app):
    """The newest entry of the mission events feed by its ``ts``; None when none."""
    payload = _endpoint_json(app, EVENTS_PATH) or {}
    dated = [e for e in payload.get("events") or []
             if isinstance(e, dict) and e.get("ts")]
    return max(dated, key=lambda e: e["ts"]) if dated else None


def _approvals_snapshot(app):
    """The approvals ledger as the pulse carries it: waiting gates, settled gates.

    Pending rows lose their ``remaining_seconds`` countdown — it ticks every
    second, which would make the stream speak at 1 Hz while a human is still
    deciding. Stripped, the feed only moves when a gate arrives, its delivery
    changes, or it is answered.
    """
    data = _endpoint_json(app, APPROVALS_PATH) or {}
    return {"pending": [{k: v for k, v in row.items() if k != "remaining_seconds"}
                        for row in (data.get("pending") or [])],
            "closed": list(data.get("closed") or [])}


def register_pulse(app) -> None:
    """Give the app one Pulse and the two routes that serve it."""
    sources = {name: (_endpoint_reader(app, path), every)
               for name, (path, every) in SOURCES.items()}
    sources["event"] = (lambda: _newest_event(app), EVENT_INTERVAL)
    sources["now"] = (tool_signals.current, 1.0)
    live = {"approvals": (lambda: _approvals_snapshot(app), APPROVALS_INTERVAL),
            "adjudicator": (_endpoint_reader(app, ADJUDICATOR_PATH), ADJUDICATOR_INTERVAL),
            "wakes": (_endpoint_reader(app, WAKES_PATH), WAKES_INTERVAL),
            "prs": (_endpoint_reader(app, PRS_PATH), PRS_INTERVAL)}
    app.pulse = _LockedPulse(sources, live=live)

    @app.get("/api/pulse")
    def pulse_get():
        """THE WHOLE PULSE: every source's latest value, plus who failed."""
        return jsonify(app.pulse.snapshot())

    @app.get("/api/pulse/events")
    def pulse_events_get():
        """THE PULSE AS A STREAM: the full snapshot first, then only what moved."""
        stream = frames(app.pulse, volatile=VOLATILE)
        return Response(stream_with_context(stream),
                        mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache",
                                 "X-Accel-Buffering": "no"})
