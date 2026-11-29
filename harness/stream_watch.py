"""THE STREAM WATCH — liveness, not silence (I-027).

A live-cascade SSE stream must never declare a running turn "abandoned" merely
because it has been quiet. Quiet is not death: a turn inside a 600 s ``run_shell``
emits no events for ten minutes and is working the whole time.

This module is PURE — no I/O, no clock, no imports beyond stdlib — so both the
Tower (``tower/app.py``) and the Edge widget (``tower/edge.py``) ask the SAME
question and can never disagree. The caller supplies machine truth
(``running``), the observed quiet duration, and whether a tool is in flight; this
returns a verdict.

Born 2026-11-05, from a repeated field frustration ("this time-out message …
never seems very stable or accurate"). Root: the Tower's stream watchdog measured
silence and called it death, at a 600 s bound BELOW the scheduler's own 900 s idle
window and the 600 s provider read timeout — so the UI killed turns the mind
still considered healthy, and losing the stream lost the reply. Same wound class
as I-023 (a watchdog stating a cause it never measured), a surviving instance.
"""

from __future__ import annotations

# The heartbeat cadence while a turn is live but quiet: often enough to reassure
# within a single provider read (read timeouts run to 600 s), never a death claim.
QUIET_HEARTBEAT_S = 15.0

# A genuine stall: running, no tool in flight, and quiet for this long. The bound
# is deliberately liberal — a full 30 minutes, DOUBLE the scheduler's own idle
# window (AEDELGARD_AGENT_TURN_IDLE, 900 s) — because slow reasoning turns can
# think in long silences without emitting an event. Erring this far on the side
# of patience means the UI can never again undercut the mind's own watchdog, and
# a hard-working turn is never flagged prematurely; a real stall is merely
# noticed later, never falsely.
STALL_S = 1800.0

_LIVE = "live"
_STALLED = "stalled"
_ENDED = "ended"


def _num(value, default: float) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return default
    if n != n or n in (float("inf"), float("-inf")):  # NaN / inf
        return default
    return n


def verdict(*, running: bool, quiet_s, tool_in_progress: bool) -> str:
    """The tier of a turn's liveness, from machine truth.

    * ``ended``   — the turn is no longer running. The stream should close and
      the client should recover the reply from history. This is a statement of
      FACT, not a guess, and never says "abandoned".
    * ``live``    — the turn is running. Quiet is expected: a tool is in flight,
      or the quiet window has not exceeded a genuine stall. NEVER a death.
    * ``stalled`` — running, no tool in flight, and quiet past ``STALL_S``. Still
      not "abandoned"; the turn may yet be alive and its work is preserved.

    Never raises: junk input degrades to the most conservative usable answer.
    """
    if not running:
        return _ENDED
    if tool_in_progress:
        return _LIVE
    quiet = _num(quiet_s, 0.0)
    if quiet >= STALL_S:
        return _STALLED
    return _LIVE


def next_poll(*, running: bool, quiet_s, tool_in_progress: bool,
              heartbeat_due: bool) -> dict:
    """What one idle tick of the stream loop should do.

    Returns ``{"kind": ...}`` where kind is one of:

    * ``"wait"``      — do nothing but keep the connection alive.
    * ``"heartbeat"`` — emit SOFT evidence the turn is alive ("still working"),
      never a death sentence. Chosen when the turn is ``live`` and a heartbeat is
      due while quiet.
    * ``"stalled"``   — emit an honest, recoverable stall notice (the work is
      preserved; the stream stays open so a late reply can still land).
    * ``"ended"``     — the turn is over; the client recovers from history.

    Never raises.
    """
    v = verdict(running=running, quiet_s=quiet_s, tool_in_progress=tool_in_progress)
    if v == _ENDED:
        return {"kind": "ended"}
    if v == _STALLED:
        return {"kind": "stalled",
                "quiet_s": _num(quiet_s, 0.0)}
    if heartbeat_due and _num(quiet_s, 0.0) > 0:
        return {"kind": "heartbeat", "quiet_s": _num(quiet_s, 0.0)}
    return {"kind": "wait"}
