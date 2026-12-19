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
        _now_utc = _dt_mod.datetime.now(_dt_mod.timezone.utc).date()
        _yesterday_utc = (_now_utc - _dt_mod.timedelta(days=1)).isoformat()
        _today_utc = _now_utc.isoformat()
        _by_turn = {}  # (channel, turn) -> the rows replayed for that turn
        for _day in (_yesterday_utc, _today_utc):
            for _item in agent.journal.read_day(_day):
                _role = _item.get("role")
                _ch   = _item.get("channel", "default")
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
