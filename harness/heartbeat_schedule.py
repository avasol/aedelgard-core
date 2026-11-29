"""Heartbeat first-delay and one-shot scheduling helpers.

Keeps validation, state persistence, status projection, and loop-step rules
out of ``harness/scheduler.py`` and ``tower/app.py`` so both modules stay
below their code-health line ceilings.
"""
from __future__ import annotations

import time as _time
from typing import Any

MIN_FIRST_DELAY = 1
MAX_FIRST_DELAY = 240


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


def status_heartbeat_schedule(scheduler: Any) -> dict[str, Any]:
    """Return status fields, tolerating uninitialized ``Scheduler.__new__`` instances."""
    return {
        "heartbeat_first_delay": getattr(scheduler, "heartbeat_first_delay", None),
        "heartbeat_oneshot": bool(getattr(scheduler, "heartbeat_oneshot", False)),
        "heartbeat_next_fire_at": getattr(scheduler, "heartbeat_next_fire_at", None),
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
