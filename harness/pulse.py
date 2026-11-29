"""THE ONE PULSE — a snapshot of many sources, and a stream that speaks on change.

One Pulse holds every source the body watches, each with its own pace: a
source is re-read only once its interval has passed on the injected clock,
and the others simply keep the value they last offered. A source that
raises is never fatal — it keeps its previous value (None if it never
answered) and is named in the snapshot's ``_errors``.

``delta`` is what makes the stream quiet: given the previous and the current
snapshot it names only what really moved, so a clock ticking inside a source
can be declared volatile and stop being news.

``frames`` turns that into Server-Sent Events: the full snapshot first, then
one plain ``data:`` frame per change, and a bare comment ping when nothing has
been said for ``keepalive`` seconds.

Deliberate boundaries:
  - Pure: stdlib only, no Flask, no threads, no network. The route layer
    (tower/pulse_routes.py) owns all of that.
  - One clock, injected. Nothing here reads the wall clock; the tests pass a
    Clock of their own and the Tower passes time.monotonic.
  - A failing source never breaks the stream: a read that raises is caught,
    named, and the last good value is served in its place.
"""

import json
import time

__all__ = ["Pulse", "delta", "frames"]


class Pulse:
    """A snapshot of several sources, each re-read at its own pace."""

    def __init__(self, sources, clock=time.monotonic):
        # sources: {name: (read, every_seconds)} — read() returns a JSON-able value
        self._sources = dict(sources)
        self.clock = clock
        self.intervals = {name: float(every) for name, (_, every) in self._sources.items()}
        self._values: dict = {}      # name -> last good value
        self._read_at: dict = {}     # name -> clock reading of the last attempt
        self._failed: set = set()    # names whose last read raised

    # ── reading ────────────────────────────────────────────────────────

    def snapshot(self) -> dict:
        """Re-read what is due, keep the rest, and report who failed."""
        now = self.clock()
        for name, (read, every) in self._sources.items():
            last = self._read_at.get(name)
            if last is not None and now - last < every:
                continue
            self._read_at[name] = now
            try:
                self._values[name] = read()
            except Exception:  # a broken source is news, never fatal
                self._failed.add(name)
            else:
                self._failed.discard(name)
        out = {name: self._values.get(name) for name in self._sources}
        if self._failed:
            out["_errors"] = sorted(self._failed)
        return out


# ── comparing ──────────────────────────────────────────────────────────

def _same(name, old, new, volatile) -> bool:
    """True when old and new are the same value, ignoring declared volatile subkeys."""
    if isinstance(old, dict) and isinstance(new, dict):
        stamps = volatile.get(name)
        if stamps:
            old = {k: v for k, v in old.items() if k not in stamps}
            new = {k: v for k, v in new.items() if k not in stamps}
    return old == new


def delta(prev, cur, volatile=None) -> dict:
    """The keys of cur that differ from prev, each with its full new value.

    A key that left cur maps to None, so a listener can let it go. ``volatile``
    is {name: (subkey, ...)}: for that source, when both values are dicts, those
    subkeys are not compared — but a source that moved elsewhere is sent whole.
    """
    volatile = volatile or {}
    out = {}
    for name, value in cur.items():
        if name not in prev or not _same(name, prev[name], value, volatile):
            out[name] = value
    for name in prev:
        if name not in cur:
            out[name] = None
    return out


# ── streaming ──────────────────────────────────────────────────────────

def _data(obj) -> str:
    return "data: " + json.dumps(obj, sort_keys=True, separators=(",", ":")) + "\n\n"


_PING = ": ping\n\n"


def frames(pulse, sleep=time.sleep, tick=1.0, keepalive=25.0, volatile=None, limit=None):
    """Yield SSE frames: the full snapshot first, then one per change, plus pings.

    ``limit`` is the total number of frames (None = forever). The generator
    never raises because a source failed — the pulse already swallowed that.
    """
    if limit is not None and limit <= 0:
        return
    prev = pulse.snapshot()
    last_sent = pulse.clock()
    sent = 1
    yield _data(prev)
    while limit is None or sent < limit:
        sleep(tick)
        cur = pulse.snapshot()
        changed = delta(prev, cur, volatile)
        prev = cur
        if changed:
            last_sent = pulse.clock()
            sent += 1
            yield _data(changed)
        elif keepalive is not None and pulse.clock() - last_sent >= keepalive:
            last_sent = pulse.clock()
            sent += 1
            yield _PING
