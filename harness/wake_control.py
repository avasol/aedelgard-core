"""One-shot wake eager-preamble, persistence, and idle-gate helpers.

Keeps wake option state, neutral eager-line rendering, and the bounded
``wait_idle`` poll out of ``harness/scheduler.py`` so it stays below its
code-health line ceiling.
"""
from __future__ import annotations

import time
from typing import Any, Callable

from . import wake_hold

WAKE_IDLE_POLL_SECONDS = 1.0
WAKE_IDLE_MAX_WAIT_SECONDS = 300.0


def init_wake_options(scheduler: Any) -> None:
    """Initialise per-promise one-shot wake option fields on ``scheduler``."""
    scheduler.pending_wake_eager = None
    scheduler.pending_wake_live = False
    scheduler.pending_wake_wait_idle = False


def load_wake_options(scheduler: Any, data: dict[str, Any]) -> None:
    """Restore persisted wake options (absent ``pending_wake_eager`` = None)."""
    scheduler.pending_wake_eager = data.get("pending_wake_eager")
    scheduler.pending_wake_live = bool(data.get("pending_wake_live", False))
    scheduler.pending_wake_wait_idle = bool(data.get("pending_wake_wait_idle", False))


def dump_wake_options(scheduler: Any, data: dict[str, Any]) -> None:
    """Persist wake options alongside an armed ``pending_wake``."""
    eager = getattr(scheduler, "pending_wake_eager", None)
    data["pending_wake_eager"] = eager if isinstance(eager, (bool, str)) else None
    data["pending_wake_live"] = bool(getattr(scheduler, "pending_wake_live", False))
    data["pending_wake_wait_idle"] = bool(
        getattr(scheduler, "pending_wake_wait_idle", False)
    )


def set_wake_options(
    scheduler: Any,
    *,
    armed: bool,
    live: bool = False,
    eager: bool | str | None = None,
    wait_idle: bool | None = None,
) -> None:
    """Bind options to an armed wake, or clear them when disarming/clearing."""
    if armed:
        scheduler.pending_wake_eager = eager
        scheduler.pending_wake_live = bool(live)
        scheduler.pending_wake_wait_idle = (
            bool(live) if wait_idle is None else bool(wait_idle)
        )
    else:
        init_wake_options(scheduler)


def render_wake_eager(topic: str) -> str:
    """Neutral, body-agnostic eager preamble line spoken before a wake turn."""
    tail = f" Resume: {topic}." if topic else ""
    return (
        "The cycle is clean and the mind is intact; back and working."
        + tail
        + " A fuller report follows shortly."
    )


def resolve_wake_eager(scheduler: Any, prompt: str) -> str | None:
    """Return the eager line for the armed wake, or ``None`` to stay silent."""
    eager = getattr(scheduler, "pending_wake_eager", None)
    live = bool(getattr(scheduler, "pending_wake_live", False))
    if eager is False:
        return None
    if isinstance(eager, str):
        return eager or None
    if eager is True:
        return scheduler._render_wake_eager(prompt)
    if live:
        return None
    return scheduler._render_wake_eager(prompt)


def wake_idle_pending(scheduler: Any) -> bool:
    """True while another turn is active in ``scheduler.agent._running_turns``."""
    try:
        running = getattr(getattr(scheduler, "agent", None), "_running_turns", None)
        if not isinstance(running, (set, frozenset, list, tuple, dict)):
            return False
        return len(running) > 0
    except Exception:
        return False


async def wait_for_wake_idle(
    scheduler: Any,
    *,
    poll_seconds: float,
    max_wait_seconds: float,
    sleep_fn: Callable[[float], Any],
    log: Any,
) -> bool:
    """Poll until no turn is live, bounded by ``max_wait_seconds``."""
    waited = 0.0
    while scheduler._wake_idle_pending():
        if waited >= max_wait_seconds:
            log.warning(
                f"One-shot wake: still a live turn after {waited:.0f}s "
                f"(bound {max_wait_seconds:.0f}s) — firing anyway "
                f"so the wake is not swallowed."
            )
            return False
        await sleep_fn(poll_seconds)
        waited += poll_seconds
    if waited:
        log.info(f"One-shot wake: waited {waited:.0f}s for the live turn to settle.")
    return True


async def run_wake_loop(
    scheduler: Any,
    *,
    grace_seconds: float,
    sleep_fn: Callable[[float], Any],
    cancelled_error: type[BaseException],
    log: Any,
) -> None:
    """Fire the armed one-shot wake once (crash-safe compare-and-clear)."""
    # The Tower holds the operator from this clock (harness/wake_hold.py); the
    # drones already out when the timer starts are the ones the wake waits on.
    scheduler._wake_due_at = time.time() + grace_seconds
    drones = wake_hold.drones_out()
    try:
        await sleep_fn(grace_seconds)
        prompt = scheduler.pending_wake
        if not prompt:
            return
        wait_idle = bool(getattr(scheduler, "pending_wake_wait_idle", False))
        # The gate never does its own idle wait here: the loop's own
        # ``_wait_for_wake_idle`` below is the wait, and until it returns the
        # Tower must show "idle_wait" (not holding), never "firing".
        await wake_hold.gate(scheduler, "Wake", drones, sleep_fn=sleep_fn,
                             log=log, wait_idle=False, mark_firing=not wait_idle)
        prompt = scheduler.pending_wake
        if not prompt:
            return
        eager_line = scheduler._resolve_wake_eager(prompt)
        log.info("One-shot wake FIRING.")
        if wait_idle:
            await scheduler._wait_for_wake_idle()
            wake_hold.set_gate(scheduler, "Wake", "firing")
        if eager_line:
            try:
                landed = await scheduler._deliver(
                    eager_line, channel_id="wake", model=None
                )
                log.info(
                    "One-shot wake: eager line %s.",
                    "delivered" if landed else "NOT delivered (advisory, non-fatal)",
                )
            except Exception as _e:
                log.warning(f"One-shot wake: eager line failed (non-fatal): {_e}")
        scheduler._wake_firing = True
        ok = await scheduler._send_agent_message(prompt=prompt, channel_id="wake")
        if ok and scheduler.pending_wake == prompt:
            scheduler.pending_wake = None
            init_wake_options(scheduler)
            scheduler._save_state()
            log.info("One-shot wake delivered and cleared.")
        elif ok:
            scheduler._wake_firing = False
            log.info("One-shot wake delivered; a wake armed mid-turn stays armed.")
        else:
            scheduler._wake_firing = False
            log.warning(
                "One-shot wake delivery failed; left armed for retry on next startup."
            )
    except cancelled_error:
        log.info("Wake loop cancelled (pending_wake left armed).")
    except Exception as e:
        log.exception(f"Wake loop error (left armed for retry): {e}")
    finally:
        scheduler._wake_due_at = None
        wake_hold.gate_done(scheduler, "Wake")   # never wipe another kind's gate
