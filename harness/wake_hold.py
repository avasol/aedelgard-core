"""THE HUSH BEFORE A SELF-WAKE: the operator's words wait, and the wake waits for drones.

A self-wake is a turn the mind starts on her own: the in-process one-shot wake
(``arm_wake(live=True)``, fires ``WAKE_GRACE_SECONDS`` after arming), the
restart wake, or a heartbeat tick. Two collisions are handled here.

1. The operator writes just before, or while, her own turn runs. The Tower used
   to hold a prompt only while a *Tower* turn ran, so a message sent during a
   wake, heartbeat, job or drone-review turn started a second turn beside it
   (docs/SPEC_turn_exclusion.md named that race and left it open). ``status``
   tells the Tower to HOLD the operator's prompt in the held-thought tray from
   ``HOLD_WINDOW_S`` before a self-wake fires until her own turn has ended.
   Nothing is dropped: when the hold clears, the Tower sends what was held as
   one message.

2. She arms a wake while drones are out. A blind timer would wake her to read
   "still running". ``gate`` makes a due wake wait until the drones that were
   already out when its timer started have finished AND been delivered by the
   drone bell (whose review is its own turn), then until no foreground turn is
   live. Both waits are bounded, so a wake is never swallowed. Drones
   dispatched after the timer started are not waited on: she cannot have
   meant them. The wake never fires early.

While a wake waits on drones the operator is NOT held: the fire time is then
unknown and could be minutes away. The Tower shows what the wake waits on.

No lock is held across a wait: each poll takes the drone locks for a set copy
and lets go. Nothing here calls a model. ``status`` never raises (it is polled).
"""
from __future__ import annotations

import time
from typing import Any, Callable

from . import background_turns

HOLD_WINDOW_S = 90.0          # hold the operator this long before a self-wake fires
DRONE_WAIT_CAP_S = 600.0      # a due wake waits at most this long for its drones
IDLE_WAIT_CAP_S = 300.0       # ...and at most this long for a live turn to settle
POLL_S = 1.0
STALE_S = 30.0                # a due clock this far past, with no gate, is a dead loop

# Channels whose turns are the mind's own, not the operator talking in the Tower.
SELF_CHANNELS = {"wake": "Wake", "heartbeat": "Heartbeat", "job": "Job",
                 "drone": "Drone review", "morning": "Morning",
                 "goodnight": "Goodnight", "dead_drop": "Dead drop", "github": "GitHub",
                 "azure": "Azure DevOps"}


def drones_out() -> frozenset:
    """Drone ids still out (running, or finished and not yet delivered). Never raises."""
    try:
        from . import drone_service
        return drone_service.pending_ids()
    except Exception:
        return frozenset()


def self_turn(agent) -> tuple[str, str] | None:
    """(turn_id, channel) of a live turn the mind started herself, or None."""
    try:
        running = set(getattr(agent, "_running_turns", ()) or ())
        channels = dict(getattr(agent, "__dict__", {}).get("_running_channels", {}) or {})
    except Exception:
        return None
    for turn_id in sorted(running):
        ch = channels.get(turn_id)
        if ch in SELF_CHANNELS:
            return turn_id, ch
    return None


def _foreground_busy(agent) -> bool:
    """A conversation turn is live (Steward/Dreamer rhythms never count)."""
    running = getattr(agent, "_running_turns", None)
    if not isinstance(running, (set, frozenset, list, tuple, dict)) or not running:
        return False
    return background_turns.split(agent)[0]


def _mirror(scheduler: Any) -> None:
    """Project the winning active gate onto ``scheduler._wake_gate``.

    Gates are kept per kind so one wake finishing can never wipe another
    kind's gate. The mirror is the single gate the Tower reads; a ``firing``
    gate wins over one that is merely waiting, so a Wake still waiting on
    drones can never hide a Heartbeat that is holding the operator."""
    gates = getattr(scheduler, "_wake_gates", None)
    winner = None
    if isinstance(gates, dict):
        for g in gates.values():
            if not isinstance(g, dict) or not g.get("kind"):
                continue
            if winner is None or (g.get("phase") == "firing"
                                  and winner.get("phase") != "firing"):
                winner = g
    scheduler._wake_gate = dict(winner) if winner else None


def set_gate(scheduler: Any, kind: str, phase: str | None, drones: int = 0) -> None:
    """Record ``kind``'s own gate phase, leaving every other kind's gate alone."""
    gates = getattr(scheduler, "_wake_gates", None)
    if not isinstance(gates, dict):
        gates = {}
        scheduler._wake_gates = gates
    gates[kind] = {"kind": kind, "phase": phase, "drones": drones}
    _mirror(scheduler)


def gate_done(scheduler: Any, kind: str | None = None) -> None:
    """Drop ``kind``'s gate — or every gate when ``kind`` is None."""
    gates = getattr(scheduler, "_wake_gates", None)
    if isinstance(gates, dict):
        if kind is None:
            gates.clear()
        else:
            gates.pop(kind, None)
    _mirror(scheduler)


async def gate(scheduler: Any, kind: str, drones: frozenset, *,
               sleep_fn: Callable[[float], Any], log: Any,
               wait_idle: bool = True, mark_firing: bool = True) -> None:
    """Hold a due self-wake until its drones are in and the mind is idle (bounded).

    Marks the gate "firing" only when it completes AND ``mark_firing`` — a
    caller that still has its own idle wait to do leaves it "idle_wait" (shown,
    but not holding). A cancel or error clears this kind's gate, so a dead gate
    can never seal the operator's prompts."""
    try:
        waited = 0.0
        left = set(drones) & set(drones_out()) if drones else set()
        while left and waited < DRONE_WAIT_CAP_S:
            set_gate(scheduler, kind, "drones", len(left))
            await sleep_fn(POLL_S)
            waited += POLL_S
            left &= set(drones_out())
        if left:
            log.warning(f"{kind} wake: {len(left)} drone(s) still out after "
                        f"{waited:.0f}s (cap {DRONE_WAIT_CAP_S:.0f}s), firing anyway.")
        elif waited:
            log.info(f"{kind} wake: waited {waited:.0f}s for its drones to report.")
        if wait_idle:
            idle = 0.0
            agent = getattr(scheduler, "agent", None)
            while idle < IDLE_WAIT_CAP_S and _foreground_busy(agent):
                set_gate(scheduler, kind, "idle_wait")   # another turn (often the operator's) runs
                await sleep_fn(POLL_S)
                idle += POLL_S
    except BaseException:
        gate_done(scheduler, kind)
        raise
    set_gate(scheduler, kind, "firing" if mark_firing else "idle_wait")


def _due(scheduler, now: float) -> tuple[str, float] | None:
    """(kind, seconds) for the next self-wake on a known, live clock, or None.

    A clock more than ``STALE_S`` in the past belongs to a loop that is gone
    (cancelled mid-sleep): it never holds the operator."""
    clocks = []
    if getattr(scheduler, "pending_wake", None) and not getattr(scheduler, "_wake_firing", False):
        clocks.append(("Wake", getattr(scheduler, "_wake_due_at", None)))
    if getattr(scheduler, "heartbeat_enabled", False):
        clocks.append(("Heartbeat", getattr(scheduler, "_heartbeat_due_at", None)))
    live = [(kind, t - now) for kind, t in clocks
            if isinstance(t, (int, float)) and now - t <= STALE_S]
    if not live:
        return None
    kind, left = min(live, key=lambda c: c[1])
    return kind, max(0.0, left)


def status(agent, now: float | None = None) -> dict:
    """What the Tower shows, and whether it must hold the operator's prompt.

    ``hold`` is True while a self-turn runs, while a due wake is about to fire,
    or within ``HOLD_WINDOW_S`` of a timed one. A wake waiting on drones does
    not hold. Never raises."""
    out = {"hold": False, "phase": None, "kind": None, "seconds": None, "drones": 0,
           "next_s": None, "window_s": HOLD_WINDOW_S}
    try:
        now = time.time() if now is None else now
        live = self_turn(agent)
        if live:
            out.update(hold=True, phase="turn", kind=SELF_CHANNELS[live[1]])
            return out
        scheduler = getattr(agent, "scheduler", None)
        if scheduler is None:
            return out
        g = getattr(scheduler, "_wake_gate", None)
        if isinstance(g, dict) and g.get("kind"):
            phase = g.get("phase")
            out.update(kind=g["kind"], phase=phase, drones=int(g.get("drones") or 0),
                       hold=phase == "firing")
            return out
        due = _due(scheduler, now)
        if due:
            out["next_s"] = round(due[1], 1)   # the Tower polls faster as it nears
        if due and due[1] <= HOLD_WINDOW_S:
            out.update(hold=True, phase="due", kind=due[0], seconds=round(due[1], 1))
    except Exception:
        return {"hold": False, "phase": None, "kind": None, "seconds": None, "drones": 0,
                "next_s": None, "window_s": HOLD_WINDOW_S}
    return out
