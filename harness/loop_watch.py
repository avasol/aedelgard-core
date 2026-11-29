"""loop_watch.py - THE LOOP WATCH: a frozen event loop names its killer.

See docs/SPEC_loop_watch.md. A daemon thread watches a monotonic heartbeat
stamped by the asyncio loop; when the loop goes silent longer than
``stall_seconds`` it dumps the stack of every thread (the culprit may be a
worker holding a lock or the GIL), once per stall. It diagnoses; it does not
cure.
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
import time
import traceback

log = logging.getLogger("aedelgard.loop_watch")

DEFAULT_STALL_SECONDS = 30.0
_OFF = {"0", "off", "false", "no"}


class LoopWatch:
    """Watches one asyncio loop's heartbeat from a daemon thread."""

    def __init__(self, loop, stall_seconds, interval, logger):
        self._loop = loop
        self.stall_seconds = stall_seconds
        self._interval = interval
        self._logger = logger
        self._check_interval = max(0.01, min(interval, stall_seconds / 4.0))
        self._last_beat = time.monotonic()
        self._loop_ident = None
        self._stalled = False
        self._stall_start = None
        self._handle = None
        self.stalls = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._watch, name="aedelgard-loop-watch", daemon=True)

    # -- heartbeat (runs on the watched loop's thread) --------------------

    def _beat(self):
        now = time.monotonic()
        silent = now - self._last_beat
        if self._stalled:
            self._stalled = False
            total = now - (self._stall_start if self._stall_start is not None else self._last_beat)
            self._logger.warning("LOOP STALL ended after %.1fs", total)
        elif silent > self.stall_seconds:
            # Whole-process or GIL-held freeze: the watcher thread was also
            # blocked during the stall, and the event loop's overdue _beat()
            # ran first upon recovery before _check() could sample the gap.
            self.stalls += 1
            self._logger.warning(
                "LOOP STALL ended after %.1fs (silent process/GIL freeze — watcher thread was also held)",
                silent,
            )
        self._last_beat = now
        if self._loop_ident is None:
            self._loop_ident = threading.get_ident()

    def _arm(self):
        self._beat()
        if not self._stop.is_set():
            self._handle = self._loop.call_later(self._interval, self._arm)

    def start(self):
        self._thread.start()
        self._loop.call_soon_threadsafe(self._arm)
        return self

    # -- watcher (runs on the daemon thread) ------------------------------

    def _watch(self):
        while not self._stop.wait(self._check_interval):
            try:
                self._check()
            except Exception as e:  # noqa: BLE001 - the watcher must never raise
                self._logger.debug(f"loop watch error: {e}")

    def _check(self):
        now = time.monotonic()
        silent = now - self._last_beat
        if silent > self.stall_seconds:
            if not self._stalled:
                self._stalled = True
                self._stall_start = self._last_beat
                self.stalls += 1
                self._dump(silent)
        elif self._stalled:
            self._stalled = False
            total = now - self._stall_start
            self._logger.warning("LOOP STALL ended after %.1fs", total)

    def _dump(self, silent):
        frames = sys._current_frames()
        names = {t.ident: t.name for t in threading.enumerate()}
        idents = list(frames)
        loop_ident = self._loop_ident
        if loop_ident in idents:
            idents.remove(loop_ident)
            idents.insert(0, loop_ident)
        parts = [f"LOOP STALL: event loop silent for {silent:.1f}s"]
        for ident in idents:
            name = names.get(ident, f"thread-{ident}")
            mark = " [LOOP THREAD]" if ident == loop_ident else ""
            parts.append(f"--- thread {name!r} (ident {ident}){mark} ---")
            parts.append("".join(traceback.format_stack(frames[ident])))
        self._logger.error("\n".join(parts))

    def stop(self):
        """End the watcher thread promptly."""
        self._stop.set()
        handle = self._handle
        if handle is not None:
            try:
                self._loop.call_soon_threadsafe(handle.cancel)
            except Exception:
                pass


def start(loop=None, stall_seconds=None, interval=None, logger=None):
    """Start watching ``loop``. Returns a LoopWatch, or None when disabled."""
    if stall_seconds is None:
        raw = os.environ.get("AEDELGARD_LOOP_WATCH_SECONDS")
        if raw is not None and raw.strip().lower() in _OFF:
            return None
        try:
            stall_seconds = float(raw) if raw is not None else DEFAULT_STALL_SECONDS
        except (TypeError, ValueError):
            stall_seconds = DEFAULT_STALL_SECONDS
    if stall_seconds <= 0:
        return None
    if interval is None:
        interval = min(1.0, stall_seconds / 4.0)
    if loop is None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = asyncio.get_event_loop()
    return LoopWatch(loop, stall_seconds, interval, logger or log).start()
