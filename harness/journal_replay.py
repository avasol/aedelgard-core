"""SEAM S5 — STARTUP JOURNAL REPLAY (extracted from harness/agent.py).

THE UNBROKEN THREAD: replay the journal into conversations so history
survives a restart. This module is a pure seam over an *agent* object: it
reads ``agent.journal``, ``agent.conversations``, ``agent.memory.memory_dir``
and calls ``agent._get_messages(channel)``. It never imports harness.agent,
so there is no circular import; the agent keeps ``MindAgent._replay_journal``
as a thin delegate to :func:`replay_journal`.
"""

import logging

log = logging.getLogger(__name__)


def _live_channels(agent) -> set:
    """Channels with a live turn right now; empty for a bare agent."""
    try:
        fn = getattr(agent, "live_channels", None)
        if callable(fn):
            live = fn()
            return set(live) if live else set()
    except Exception:
        return set()
    return set()


def _messages_for(agent, channel: str) -> list:
    """The live message list for ``channel`` (never raises)."""
    getter = getattr(agent, "_get_messages", None)
    if callable(getter):
        return getter(channel)
    conversations = agent.__dict__.setdefault("conversations", {})
    return conversations.setdefault(channel, [])


def record_local_delivery(agent, channel: str, message: str) -> None:
    """LIVE PARITY: mirror a local (journal) delivery into the in-memory thread.

    ``deliver_local`` files the line to disk; without this mirror the live
    prompt stays blind to it until the next restart replays the journal.
    When the channel has a turn IN FLIGHT the mirror is parked: splicing an
    assistant line between a ``tool_use`` block and its ``tool_result``
    corrupts the cascade, so the line is deferred to turn completion
    (see :func:`flush_deferred_deliveries`). Never raises.
    """
    if agent is None or not message:
        return
    msg = {"role": "assistant", "content": message}
    if channel in _live_channels(agent):
        deferred = agent.__dict__.setdefault("_deferred_local_deliveries", {})
        deferred.setdefault(channel, []).append(msg)
        return
    _messages_for(agent, channel).append(msg)


def flush_deferred_deliveries(agent, channel: str) -> None:
    """Extend the live thread with any lines parked while a turn was in flight.

    A no-op while ``channel`` still has a live turn (the deferral stays queued)
    and a no-op when nothing was deferred. Never raises.
    """
    if agent is None or not channel:
        return
    if channel in _live_channels(agent):
        return
    try:
        deferred = agent.__dict__.get("_deferred_local_deliveries")
        if not isinstance(deferred, dict):
            return
        queued = deferred.pop(channel, None)
        if not queued:
            return
        _messages_for(agent, channel).extend(queued)
    except Exception as e:
        log.warning("Deferred local delivery flush failed for %s: %s", channel, e)


def _owner_aliases(agent) -> set:
    """Journal channels that ARE the unified owner thread ('tower' at least).

    The Discord owner DM is one conversation with the Tower, so its rows are
    replayed into the tower thread instead of a dead separate history. A bare
    agent (no ``memory_dir``) or an unreadable mind root falls back to
    ``{"tower"}``. Never raises.
    """
    try:
        from .channel_migration import owner_channel_aliases
        from pathlib import Path
        aliases = set(owner_channel_aliases(Path(agent.memory.memory_dir).parent))
    except Exception as e:
        log.debug("owner aliases unavailable for replay: %s", e)
        aliases = set()
    aliases.add("tower")
    return aliases


def replay_journal(agent):
    """THE UNBROKEN THREAD: replay the journal into conversations so
    history survives a restart. Roles/channels round-trip verbatim;
    system rows are skipped (not API-sendable). Event rows are honoured
    per channel: '[conversation cleared]' empties that channel's list and
    a '[rollover]' event reseeds it from meta['carry']. Best-effort — a
    corrupt day file must never block startup.

    Cross-day fix (v0.21.29): journal filenames are UTC-dated
    (datetime.now(timezone.utc)), but the previous code read only
    date.today() — local date. On cold boot in CET the morning,
    yesterday's late-evening conversations live in a UTC file from
    yesterday. We now read: yesterday UTC + today UTC (both), so
    history is never lost on an overnight restart.
    """
    try:
        import datetime as _dt_mod, json as _json_mod
        _aliases = _owner_aliases(agent)
        _now_utc = _dt_mod.datetime.now(_dt_mod.timezone.utc).date()
        _yesterday_utc = (_now_utc - _dt_mod.timedelta(days=1)).isoformat()
        _today_utc = _now_utc.isoformat()
        _by_turn = {}  # (channel, turn) -> the rows replayed for that turn
        for _day in (_yesterday_utc, _today_utc):
            for _item in agent.journal.read_day(_day):
                _role = _item.get("role")
                _ch   = _item.get("channel", "default")
                # THE UNIFIED OWNER DM: rows the Discord DM filed under its own
                # conv (or a legacy dm:<sender>) are the Tower thread now, so
                # replay continues one history on one surface.
                if _ch in _aliases:
                    _ch = "tower"
                if _role == "event":
                    _content = _item.get("content", "")
                    if _content == "[turn rolled back]":
                        # The live turn dropped its rows; so does replay.
                        _rows = _by_turn.pop((_ch, (_item.get("meta") or {}).get("turn")), [])
                        _msgs = agent._get_messages(_ch)
                        _msgs[:] = [m for m in _msgs if not any(m is r for r in _rows)]
                    elif _content == "[conversation cleared]":
                        agent.conversations[_ch] = []
                    elif isinstance(_content, str) and _content.startswith("[rollover]"):
                        _carry = (_item.get("meta") or {}).get("carry")
                        if isinstance(_carry, list):
                            agent.conversations[_ch] = list(_carry)
                    continue
                if _role not in ("user", "assistant"):
                    continue
                _content = _item.get("content", "")
                # Content stored as JSON string for multimodal — try to
                # restore the list so the API receives the right shape.
                if isinstance(_content, str) and _content.startswith("["):
                    try:
                        _content = _json_mod.loads(_content)
                    except Exception:
                        pass
                # THE REFERENCE: old inline media becomes references so a
                # replay never re-sends base64. Failure keeps the original.
                try:
                    from . import media as _media
                    _content, _ = _media.dehydrate(
                        agent.memory.memory_dir, _content, "replay")
                except Exception:
                    pass
                _msg = {"role": _role, "content": _content}
                agent._get_messages(_ch).append(_msg)
                _turn = (_item.get("meta") or {}).get("turn")
                if _turn:
                    _by_turn.setdefault((_ch, _turn), []).append(_msg)
        _counts = {k: len(v) for k, v in agent.conversations.items()}
        if _counts:
            log.info("Journal replay: restored %s",
                     ", ".join(f"{ch}:{n}" for ch, n in _counts.items()))
    except Exception as _e:
        log.warning("Journal replay failed (non-fatal): %s", _e)
