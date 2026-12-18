"""Heartbeat first-delay and one-shot scheduling helpers.

Keeps validation, state persistence, status projection, and loop-step rules
out of ``harness/scheduler.py`` and ``tower/app.py`` so both modules stay
below their code-health line ceilings.
"""
from __future__ import annotations

import asyncio
import time as _time
import logging
from typing import Any

from . import wake_hold

_NULL_LOG = logging.getLogger("aedelgard.heartbeat")

MIN_FIRST_DELAY = 1
MAX_FIRST_DELAY = 240
# A beat that fell due while the body was down fires this long after boot.
RESUME_GRACE_SECONDS = 60


def parse_first_delay(raw: Any) -> int | None:
    """Validate an optional initial heartbeat delay in minutes (1..240).

    Rejects booleans, floats, empty/non-integer strings, and out-of-range
    values. Returns ``None`` when ``raw`` is ``None``.
    """
    if raw is None:
        return None
    if isinstance(raw, bool) or isinstance(raw, float):
        raise ValueError("first_delay must be an integer between 1 and 240 minutes")
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            raise ValueError("first_delay must be an integer between 1 and 240 minutes")
        try:
            val = int(s)
        except ValueError as exc:
            raise ValueError(
                "first_delay must be an integer between 1 and 240 minutes"
            ) from exc
    elif isinstance(raw, int):
        val = raw
    else:
        raise ValueError("first_delay must be an integer between 1 and 240 minutes")
    if val < MIN_FIRST_DELAY or val > MAX_FIRST_DELAY:
        raise ValueError(
            f"first_delay must be between {MIN_FIRST_DELAY} and {MAX_FIRST_DELAY} minutes"
        )
    return val


def parse_heartbeat_request(data: dict[str, Any]) -> dict[str, Any]:
    """Validate a ``POST /api/scheduler/heartbeat`` JSON payload.

    Returns kwargs ready for ``Scheduler.set_heartbeat(**req)`` or raises
    ``ValueError`` with a user-facing message on invalid input.
    """
    if not isinstance(data, dict):
        raise ValueError("Request body must be a JSON object")

    enabled = data.get("enabled")
    if enabled is None:
        raise ValueError("Missing 'enabled' field")
    if not isinstance(enabled, bool):
        raise ValueError("'enabled' must be a boolean")

    raw_interval = data.get("interval")
    if raw_interval is None:
        interval = None
    elif isinstance(raw_interval, (bool, float)):
        raise ValueError("'interval' must be an integer")
    else:
        try:
            interval = int(raw_interval)
        except (TypeError, ValueError) as exc:
            raise ValueError("'interval' must be an integer") from exc

    first_delay = parse_first_delay(data.get("first_delay"))

    raw_oneshot = data.get("oneshot", False)
    if raw_oneshot is None:
        oneshot = False
    elif isinstance(raw_oneshot, bool):
        oneshot = raw_oneshot
    else:
        raise ValueError("'oneshot' must be a boolean")

    prompt = data.get("prompt", data.get("heartbeat_prompt"))

    return {
        "enabled": enabled,
        "interval": interval,
        "prompt": prompt,
        "first_delay": first_delay,
        "oneshot": oneshot,
    }


def init_heartbeat_schedule(scheduler: Any) -> None:
    """Attach default first_delay/oneshot/next_fire_at/end_at_goodnight fields."""
    scheduler.heartbeat_first_delay = None
    scheduler.heartbeat_oneshot = False
    scheduler.heartbeat_next_fire_at = None
    scheduler.heartbeat_end_at_goodnight = False
    # Loop lifecycle: which arm generation is current, and how many ticks are
    # mid-turn right now (a tick in flight is NEVER cancelled by a re-arm).
    scheduler._heartbeat_gen = 0
    scheduler._heartbeat_in_flight = 0


def load_heartbeat_schedule(scheduler: Any, data: dict[str, Any]) -> None:
    """Hydrate first_delay/oneshot/next_fire_at/end_at_goodnight from state."""
    if not scheduler.heartbeat_enabled:
        init_heartbeat_schedule(scheduler)
        return
    try:
        scheduler.heartbeat_first_delay = parse_first_delay(
            data.get("heartbeat_first_delay")
        )
    except ValueError:
        scheduler.heartbeat_first_delay = None
    scheduler.heartbeat_oneshot = bool(data.get("heartbeat_oneshot", False))
    scheduler.heartbeat_end_at_goodnight = bool(
        data.get("heartbeat_end_at_goodnight", False)
    )
    nfa = data.get("heartbeat_next_fire_at")
    scheduler.heartbeat_next_fire_at = float(nfa) if isinstance(nfa, (int, float)) else None


def dump_heartbeat_schedule(scheduler: Any, data: dict[str, Any]) -> None:
    """Serialize first_delay/oneshot/next_fire_at/end_at_goodnight into state dict."""
    first_delay = getattr(scheduler, "heartbeat_first_delay", None)
    oneshot = bool(getattr(scheduler, "heartbeat_oneshot", False))
    next_fire_at = getattr(scheduler, "heartbeat_next_fire_at", None)
    end_at_goodnight = bool(getattr(scheduler, "heartbeat_end_at_goodnight", False))
    if first_delay is not None:
        data["heartbeat_first_delay"] = first_delay
    if oneshot:
        data["heartbeat_oneshot"] = True
    if next_fire_at is not None:
        data["heartbeat_next_fire_at"] = next_fire_at
    if end_at_goodnight:
        data["heartbeat_end_at_goodnight"] = True


def next_fire_in(scheduler: Any, now: float | None = None) -> float | None:
    """Seconds until the heartbeat really fires, or None when off/unknown.

    The ONE clock every countdown reads: the running loop's own sleep
    (``_heartbeat_due_at``, set by ``run_heartbeat_loop``), else the persisted
    ``heartbeat_next_fire_at``. ``started_at + k*interval`` is NOT the fire
    time: it ignores ``first_delay`` and the drift of each tick's turn.
    Relative seconds, so a browser on another machine needs no clock sync.
    0 means due (a gate or the turn may still be running)."""
    if not getattr(scheduler, "heartbeat_enabled", False):
        return None
    now = _time.time() if now is None else now
    for name in ("_heartbeat_due_at", "heartbeat_next_fire_at"):
        t = getattr(scheduler, name, None)
        if isinstance(t, (int, float)):
            return round(max(0.0, t - now), 1)
    return None


def status_heartbeat_schedule(scheduler: Any) -> dict[str, Any]:
    """Return status fields, tolerating uninitialized ``Scheduler.__new__`` instances."""
    return {
        "heartbeat_first_delay": getattr(scheduler, "heartbeat_first_delay", None),
        "heartbeat_oneshot": bool(getattr(scheduler, "heartbeat_oneshot", False)),
        "heartbeat_next_fire_at": getattr(scheduler, "heartbeat_next_fire_at", None),
        "heartbeat_next_in": next_fire_in(scheduler),
        "heartbeat_end_at_goodnight": bool(
            getattr(scheduler, "heartbeat_end_at_goodnight", False)
        ),
    }


def apply_heartbeat_schedule(
    scheduler: Any,
    enabled: bool,
    first_delay: int | None,
    oneshot: bool,
    end_at_goodnight: bool | None = None,
) -> None:
    """Validate and apply enabled/first_delay/oneshot/timestamps on Scheduler.

    ``end_at_goodnight`` is the opt-in that lets goodnight STOP a heartbeat;
    ``None`` keeps the current preference so a plain re-arm does not silently
    flip it. Disabling always clears the opt-in: it belongs to the arm that is
    ending, so a later re-arm has to ask for it again.
    """
    if not isinstance(oneshot, bool):
        raise ValueError("'oneshot' must be a boolean")
    if end_at_goodnight is not None and not isinstance(end_at_goodnight, bool):
        raise ValueError("'end_at_goodnight' must be a boolean")
    validated_delay = parse_first_delay(first_delay) if enabled else None

    scheduler.heartbeat_enabled = enabled
    if not enabled:
        scheduler.heartbeat_first_delay = None
        scheduler.heartbeat_oneshot = False
        scheduler.heartbeat_next_fire_at = None
        scheduler.heartbeat_end_at_goodnight = False
        return
    if end_at_goodnight is not None:
        scheduler.heartbeat_end_at_goodnight = end_at_goodnight
    elif not hasattr(scheduler, "heartbeat_end_at_goodnight"):
        scheduler.heartbeat_end_at_goodnight = False
    now = _time.time()
    scheduler.heartbeat_started_at = now
    scheduler.heartbeat_first_delay = validated_delay
    scheduler.heartbeat_oneshot = oneshot
    delay_min = (
        validated_delay if validated_delay is not None else scheduler.heartbeat_interval
    )
    scheduler.heartbeat_next_fire_at = now + delay_min * 60


def next_heartbeat_sleep_seconds(scheduler: Any) -> float:
    """Return the next sleep duration in seconds (first_delay if set, else interval)."""
    first_delay = getattr(scheduler, "heartbeat_first_delay", None)
    minutes = first_delay if first_delay is not None else scheduler.heartbeat_interval
    return minutes * 60


def resume_sleep_seconds(scheduler: Any, pause: float, now: float | None = None) -> float:
    """The first sleep of a loop: what is LEFT of the persisted fire time.

    A restart used to start the whole interval (or first_delay) over, so a
    body restarted more often than its interval never beat. The saved
    ``heartbeat_next_fire_at`` is honoured when it is sooner than ``pause``;
    an overdue beat waits ``RESUME_GRACE_SECONDS``. Never longer than ``pause``.
    """
    nfa = getattr(scheduler, "heartbeat_next_fire_at", None)
    if not isinstance(nfa, (int, float)) or isinstance(nfa, bool):
        return pause
    remaining = nfa - (_time.time() if now is None else now)
    if remaining >= pause - 1:   # a fresh arm: its saved time IS the pause
        return pause
    return min(pause, max(remaining, RESUME_GRACE_SECONDS))


def consume_heartbeat_before_fire(scheduler: Any) -> bool:
    """Update and persist heartbeat state *before* invoking the agent turn.

    Returns ``True`` if this fire was a one-shot (caller should break out of
    the loop after the turn finishes without clobbering any state re-armed
    during the turn).
    """
    was_oneshot = bool(getattr(scheduler, "heartbeat_oneshot", False))
    if was_oneshot:
        scheduler.heartbeat_enabled = False
        scheduler.heartbeat_oneshot = False
        scheduler.heartbeat_first_delay = None
        scheduler.heartbeat_next_fire_at = None
    else:
        scheduler.heartbeat_first_delay = None
        scheduler.heartbeat_next_fire_at = (
            _time.time() + scheduler.heartbeat_interval * 60
        )
    scheduler._save_state()
    return was_oneshot


# ── Goodnight vs. the standing heartbeat ─────────────────────────


def goodnight_stops_heartbeat(scheduler: Any) -> bool:
    """True only when the RUNNING heartbeat opted into ending at goodnight.

    A standing task-monitor heartbeat (the default) is meant to keep watch
    through the night, so goodnight must not silence it. Only an explicit
    ``end_at_goodnight=True`` on an enabled heartbeat yields ``True``.
    """
    if not getattr(scheduler, "heartbeat_enabled", False):
        return False
    return bool(getattr(scheduler, "heartbeat_end_at_goodnight", False))


def _heartbeat_label(scheduler: Any) -> str:
    """Human-readable name for the current heartbeat (its prompt, else generic)."""
    prompt = getattr(scheduler, "heartbeat_prompt", None)
    return str(prompt) if prompt else "the standing heartbeat"


# ── Loop lifecycle: generations, in-flight ticks, thread-safe retirement ──
#
# A heartbeat ARM is identified by a generation number (`_heartbeat_gen`). A
# re-arm bumps the generation, so every superseded loop learns on its next
# iteration that it is stale and exits INSTEAD of looping beside the new one.
# An in-flight tick is never cancelled (its turn must finish and deliver);
# a merely sleeping loop IS cancelled, via `loop.call_soon_threadsafe` when
# the call arrives from another thread (the Flask endpoint).


def heartbeat_gen(scheduler: Any) -> int:
    """Current arm generation (0 before the first arm)."""
    return int(getattr(scheduler, "_heartbeat_gen", 0) or 0)


def heartbeat_in_flight(scheduler: Any) -> int:
    """How many heartbeat ticks are mid-turn right now."""
    return int(getattr(scheduler, "_heartbeat_in_flight", 0) or 0)


def _current_task() -> Any:
    """The asyncio.Task running us, or None off the event loop."""
    try:
        return asyncio.current_task()
    except RuntimeError:
        return None


def _is_done(task: Any) -> bool:
    try:
        return bool(task.done())
    except Exception:
        return True


def _task_loop(task: Any, scheduler: Any) -> Any:
    """The event loop a task belongs to (falls back to the scheduler's loop)."""
    get_loop = getattr(task, "get_loop", None)
    if callable(get_loop):
        try:
            loop = get_loop()
        except Exception:
            loop = None
        if loop is not None:
            return loop
    return getattr(scheduler, "_loop", None)


def cancel_task_threadsafe(task: Any, scheduler: Any = None) -> bool:
    """Cancel ``task`` from ANY thread via ``loop.call_soon_threadsafe``."""
    loop = _task_loop(task, scheduler)
    if loop is not None:
        try:
            if loop.is_running():
                loop.call_soon_threadsafe(task.cancel)
                return True
        except RuntimeError:
            pass
    try:
        task.cancel()
        return True
    except Exception:
        return False


def bump_heartbeat_gen(scheduler: Any) -> int:
    """Retire every currently running loop; return the NEW generation."""
    gen = heartbeat_gen(scheduler) + 1
    scheduler._heartbeat_gen = gen
    return gen


def retire_heartbeat_task(scheduler: Any, *, log: Any = None) -> int:
    """Supersede the running heartbeat loop; return the NEW generation.

    The tick we are inside of (``asyncio.current_task()``) and any tick that is
    in flight are retired by GENERATION only — cancelling them would kill a
    turn mid-``agent.respond`` and the report would never reach the user. A
    loop that is merely sleeping is cancelled, thread-safely when we are not on
    its event-loop thread.
    """
    gen = bump_heartbeat_gen(scheduler)
    stale = getattr(scheduler, "_heartbeat_task", None)
    scheduler._heartbeat_task = None
    if stale is None or _is_done(stale):
        return gen
    if stale is _current_task():
        return gen  # re-arm from inside our own tick: let the turn finish
    if heartbeat_in_flight(scheduler) > 0:
        return gen  # a tick is mid-turn somewhere: gen-gate it, never cancel
    if cancel_task_threadsafe(stale, scheduler) and log is not None:
        log.info("Superseded heartbeat loop cancelled (retired by generation).")
    return gen


def arm_heartbeat_loop(scheduler: Any, *, loop_coro: Any, log: Any = None) -> Any:
    """Retire the superseded loop, then start one fresh arm on the right thread."""
    gen = retire_heartbeat_task(scheduler, log=log)
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    interval = getattr(scheduler, "heartbeat_interval", 0)
    if running is not None:
        # Called from within the event loop (start(), or a tick re-arming)
        task = running.create_task(loop_coro(gen))
        if log is not None:
            log.info(f"Heartbeat ENABLED (every {interval}m)")
        return task
    loop = getattr(scheduler, "_loop", None)
    if loop is not None and loop.is_running():
        # Called from a non-async thread (e.g. Flask) — schedule onto the loop
        task = asyncio.run_coroutine_threadsafe(loop_coro(gen), loop)
        if log is not None:
            log.info(f"Heartbeat ENABLED (every {interval}m) [cross-thread]")
        return task
    if log is not None:
        log.warning("Heartbeat requested but no event loop available")
    return None


def _register_loop_task(scheduler: Any, gen: int) -> None:
    """Point ``_heartbeat_task`` at the real asyncio.Task for the current arm."""
    me = _current_task()
    if me is not None and heartbeat_gen(scheduler) == gen:
        scheduler._heartbeat_task = me


async def run_heartbeat_loop(
    scheduler: Any,
    gen: int | None = None,
    *,
    sleep_fn: Any = None,
    default_prompt: str | None = None,
    log: Any = None,
) -> None:
    """One heartbeat loop generation: sleep, tick, repeat until retired.

    ``gen`` is the arm generation this loop belongs to; ``None`` adopts the
    current one (a loop started straight from ``start()``). A re-arm bumps the
    generation, so a superseded loop stops after its in-flight tick finishes
    rather than sleeping alongside the new loop and double-firing.
    """
    sleep = sleep_fn or asyncio.sleep
    gen = int(gen) if gen is not None else heartbeat_gen(scheduler)
    _register_loop_task(scheduler, gen)
    first = True
    try:
        while getattr(scheduler, "heartbeat_enabled", False) and heartbeat_gen(scheduler) == gen:
            drones = wake_hold.drones_out()   # out when this timer started
            pause = next_heartbeat_sleep_seconds(scheduler)
            if first:   # resume the persisted clock instead of starting it over
                pause, first = resume_sleep_seconds(scheduler, pause), False
            due_at = scheduler._heartbeat_due_at = _time.time() + pause   # the real clock, for the Tower
            try:
                await sleep(pause)
            finally:
                if getattr(scheduler, "_heartbeat_due_at", None) == due_at:
                    scheduler._heartbeat_due_at = None
            if not getattr(scheduler, "heartbeat_enabled", False):
                break
            if heartbeat_gen(scheduler) != gen:
                break  # superseded while we slept — retire quietly
            await wake_hold.gate(scheduler, "Heartbeat", drones, sleep_fn=sleep,
                                 log=log or _NULL_LOG)
            if not getattr(scheduler, "heartbeat_enabled", False) or heartbeat_gen(scheduler) != gen:
                wake_hold.gate_done(scheduler, "Heartbeat")
                break  # disabled or re-armed while the tick waited
            prompt = scheduler.heartbeat_prompt or default_prompt
            was_oneshot = consume_heartbeat_before_fire(scheduler)
            if log is not None:
                kind = "custom" if scheduler.heartbeat_prompt else "default"
                log.info(f"Heartbeat firing... (prompt: {kind})")
            scheduler._heartbeat_in_flight = heartbeat_in_flight(scheduler) + 1
            try:
                await scheduler._send_agent_message(prompt=prompt, channel_id="heartbeat")
            finally:
                scheduler._heartbeat_in_flight = max(0, heartbeat_in_flight(scheduler) - 1)
                wake_hold.gate_done(scheduler, "Heartbeat")
            if was_oneshot or heartbeat_gen(scheduler) != gen:
                break
    except asyncio.CancelledError:
        if log is not None:
            log.info("Heartbeat loop cancelled.")
    except Exception as e:  # a broken tick must never kill the arm silently
        if log is not None:
            log.exception(f"Heartbeat loop error: {e}")
    finally:
        # A loop that leaves mid-gate must not leave the Tower holding: clear a
        # heartbeat gate unless a newer generation already owns it.
        gates = getattr(scheduler, "_wake_gates", None)
        if isinstance(gates, dict) and "Heartbeat" in gates:
            owns_gate = True
        else:
            g = getattr(scheduler, "_wake_gate", None)
            owns_gate = isinstance(g, dict) and g.get("kind") == "Heartbeat"
        if owns_gate and heartbeat_gen(scheduler) == gen:
            wake_hold.gate_done(scheduler, "Heartbeat")


def goodnight_prompt(scheduler: Any, note: str = "") -> str:
    """Build the goodnight turn prompt, honest about the heartbeat's fate."""
    prompt = (
        "[SYSTEM:GOODNIGHT_ROUTINE] It is 21:00 CET. "
        "Wish the user a peaceful good night. "
        "Offer a brief reflection on the day if anything notable happened. "
        "If you keep a diary, this is a good moment to write an entry. "
    )
    if goodnight_stops_heartbeat(scheduler):
        prompt += (
            "After this message, you will enter REST — the heartbeat task "
            f"({_heartbeat_label(scheduler)}) will be disabled until morning."
        )
    else:
        prompt += (
            "Your standing heartbeat keeps watch through the night and will "
            "check in as usual; nothing on your side goes quiet."
        )
    if note:
        prompt += "\n\n" + note
    return prompt
