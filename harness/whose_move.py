"""WHOSE MOVE — the one truth about whose turn it is (SPEC_whose_move_discord.md).

The ONLY source is :func:`harness.assignments.next_action` (the trusted lifecycle
projection). Labels are byte-identical to the Tower hover (``whoseMoveText`` in
``tower/templates/chat.html``), so the bot's own Discord status and each reply's
strip say exactly what the app says.

Pure where possible: nothing here raises into a reply or the scheduler.
"""
from __future__ import annotations

import asyncio
import logging

from . import assignments

log = logging.getLogger("aedelgard.channels")

_LABELS = {
    "waiting_user": {"key": "yours", "emoji": "\U0001f7e0",
                     "text": "Your move \u2014 a result is waiting for you"},
    "working": {"key": "mine", "emoji": "\U0001f535",
                "text": "My move \u2014 I'm working on it"},
    "ready": {"key": "none", "emoji": "\u26aa", "text": "Nothing waiting"},
    "completed": {"key": "none", "emoji": "\u26aa", "text": "Nothing waiting"},
}

_UNKNOWN = {"key": "unknown", "emoji": "\u26ab",
            "text": "Unknown \u2014 couldn't read the job state"}

# The live-turn source: fn() -> iterable of channels with a turn in flight.
# Unset (None) or raising counts as "no live turns"; never raises out.
_LIVE_TURNS = None

# The pending-work source: fn() -> bool, truthy when work is promised but its
# turn has not started yet. Unset (None) or raising counts as no pending work.
_PENDING_WORK = None

# The heartbeat-watch source: fn() -> dict | None describing an armed watcher
# ({"enabled": bool, "interval": int, "topic": str | None}). Unset (None) or a
# raising callable counts as no active heartbeat watch; never raises out.
_HEARTBEAT_WATCH = None

# The PR-watch source: fn() -> int, the number of watched pull requests with
# checks still in flight. Unset (None), raising, a bool, or a non-positive value
# all count as "no PRs in flight"; never raises out.
_PR_WATCH = None


def set_pr_watch(fn) -> None:
    """Register the PR-watch source (``fn() -> int``).

    Unset (``None``) or a raising callable means no watched PRs in flight.
    Registering a source never raises and never blocks a caller.
    """
    global _PR_WATCH
    _PR_WATCH = fn


def _pr_watch() -> int:
    """How many watched PRs still have checks in flight (0 when unknown).

    Returns ``0`` when no source is registered, the call raises, the value is a
    bool, or the value is not a positive integer. Never raises.
    """
    fn = _PR_WATCH
    if fn is None:
        return 0
    try:
        value = fn()
    except Exception:
        return 0
    if isinstance(value, bool):
        return 0
    try:
        count = int(value)
    except Exception:
        return 0
    return count if count > 0 else 0


def set_heartbeat_watch(fn) -> None:
    """Register the heartbeat-watch source (``fn() -> dict | None``).

    Unset (``None``) or a raising callable means no armed heartbeat watch.
    Registering a source never raises and never blocks a caller: the failure is
    contained here and at read time.
    """
    global _HEARTBEAT_WATCH
    _HEARTBEAT_WATCH = fn


def _heartbeat() -> dict | None:
    """The armed heartbeat watch, or ``None`` when nothing is armed.

    Returns ``{"enabled": True, "interval": int, "topic": str | None}`` only
    when the registered source reports a truthy ``enabled``. Never raises.
    """
    fn = _HEARTBEAT_WATCH
    if fn is None:
        return None
    try:
        found = fn()
    except Exception:
        return None
    if not isinstance(found, dict) or not found.get("enabled"):
        return None
    try:
        interval = int(found.get("interval") or 0)
    except Exception:
        interval = 0
    topic = found.get("topic")
    if topic is not None and not isinstance(topic, str):
        topic = str(topic)
    return {"enabled": True, "interval": interval, "topic": topic}


def set_pending_work(fn) -> None:
    """Register the pending-work source (``fn() -> bool``).

    Unset (``None``) or a raising callable means no pending work. Registering a
    source never raises and never blocks a caller: the failure is contained here
    and at read time.
    """
    global _PENDING_WORK
    _PENDING_WORK = fn


def _pending() -> bool:
    """True when the registered source reports promised work. Never raises."""
    fn = _PENDING_WORK
    if fn is None:
        return False
    try:
        return bool(fn())
    except Exception:
        return False


def set_live_turns(fn) -> None:
    """Register the live-turn source (``fn() -> iterable of channels``).

    Unset (``None``) or a raising callable means no live turns. Registering a
    source never raises and never blocks a caller: the failure is contained here
    and at read time.
    """
    global _LIVE_TURNS
    _LIVE_TURNS = fn


def _live() -> bool:
    """True when the registered source reports any live turn. Never raises."""
    fn = _LIVE_TURNS
    if fn is None:
        return False
    try:
        return bool(any(fn()))
    except Exception:
        return False


def current() -> dict | None:
    """The one truth about whose move it is, now including live turns.

    ``assignments.next_action()``, except that a ``ready``/``completed`` state
    is upgraded to ``working`` while EITHER a live-turn source reports any live
    turn OR the pending-work source reports promised work, and otherwise to
    ``watching`` while a heartbeat watcher is armed.
    ``waiting_user``, ``working`` and unknown states pass through unchanged.
    Never raises: an unreadable projection yields ``None`` (the unknown label).
    """
    try:
        next_action = assignments.next_action()
    except Exception:
        return None
    if not isinstance(next_action, dict):
        return next_action
    state = next_action.get("state")
    if state in ("ready", "completed"):
        if _live() or _pending():
            upgraded = dict(next_action)
            upgraded["state"] = "working"
            return upgraded
        heartbeat = _heartbeat()
        if heartbeat:
            watching = dict(next_action)
            watching["state"] = "watching"
            watching["heartbeat"] = heartbeat
            return watching
        pr_count = _pr_watch()
        if pr_count > 0:
            pr_watching = dict(next_action)
            pr_watching["state"] = "watching"
            pr_watching["pr_watch"] = pr_count
            return pr_watching
    return next_action


def _watching_label(next_action: dict) -> dict:
    """The ``watching`` label: blue, key ``mine``, topic/interval/PR aware."""
    if not next_action.get("heartbeat"):
        pr_count = next_action.get("pr_watch")
        if (isinstance(pr_count, int) and not isinstance(pr_count, bool)
                and pr_count > 0):
            text = "Watching 1 PR" if pr_count == 1 else f"Watching {pr_count} PRs"
            return {"key": "mine", "emoji": "\U0001f535", "text": text}
    heartbeat = next_action.get("heartbeat")
    if not isinstance(heartbeat, dict):
        heartbeat = {}
    topic = heartbeat.get("topic")
    if not isinstance(topic, str):
        topic = ""
    try:
        interval = int(heartbeat.get("interval") or 0)
    except Exception:
        interval = 0
    if topic and interval > 0:
        text = f"Watching {topic} \u00b7 every {interval}m"
    elif topic:
        text = f"Watching {topic}"
    elif interval > 0:
        text = f"Watching \u00b7 every {interval}m"
    else:
        text = "Watching"
    return {"key": "mine", "emoji": "\U0001f535", "text": text}


def label(next_action) -> dict:
    """Map a ``next_action`` projection to ``{"key","emoji","text"}``.

    Anything unreadable or unrecognised resolves to the unknown label; never
    raises.
    """
    try:
        state = next_action.get("state") if isinstance(next_action, dict) else None
        if state == "watching":
            return _watching_label(next_action)
        found = _LABELS.get(state)
        if found is None:
            return dict(_UNKNOWN)
        return dict(found)
    except Exception:
        return dict(_UNKNOWN)


def chip(get=None) -> str:
    """The reply chip: ``f"{emoji} **{text}**"``.

    ``get`` defaults to :func:`current`, read at CALL time so a monkeypatched or
    reconfigured assignments module and the live-turn source are honoured.
    A raising ``get`` yields the unknown chip.
    """
    try:
        found = label(current() if get is None else get())
        return f"{found['emoji']} **{found['text']}**"
    except Exception:
        return f"{_UNKNOWN['emoji']} **{_UNKNOWN['text']}**"


async def presence_loop(hub, get=None, interval=5.0, max_ticks=None,
                        sleep=asyncio.sleep) -> None:
    """Broadcast the bot's status to every connected channel on change only.

    A tick computes the label and calls
    ``hub.broadcast("presence", {"state": key, "text": text})`` only when
    ``(key, text, hub.signature())`` differs from the last SENT triple — so a
    reconnect, a channel restart, or a text transition within one key (e.g.
    working -> watching) re-sends. Nothing connected means nothing sent and
    nothing remembered. Never raises (except cancellation).
    """
    last = None
    ticks = 0
    while max_ticks is None or ticks < max_ticks:
        ticks += 1
        try:
            try:
                state = get() if get is not None else current()
            except Exception as exc:
                log.warning(f"Whose-move read failed: {exc}")
                state = None
            found = label(state)
            signature = hub.signature()
            if signature:
                pair = (found["key"], found["text"], signature)
                if pair != last:
                    await hub.broadcast("presence", {"state": found["key"],
                                                     "text": found["text"]})
                    last = pair
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning(f"Whose-move presence tick failed: {exc}")
        if max_ticks is not None and ticks >= max_ticks:
            break
        try:
            await sleep(interval)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
