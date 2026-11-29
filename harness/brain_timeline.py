"""THE SWAPPING BRAIN — which model carried each stretch of the conversation.

The journal now records, on every assistant item, the model that produced the
reply (docs/SPEC_palace_convoy.md §9). Replies journaled before that change are
honestly "not recorded": nothing here backfills or guesses a model for them.

``segments`` is pure: it folds consecutive replies by the same model into one
stretch. ``timeline`` reads the journal through ``items_since`` and never raises.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

__all__ = ["segments", "timeline"]

_DAYS_DEFAULT = 30


def _model(item):
    """The model recorded on an item, or None when it was not recorded."""
    meta = item.get("meta")
    if not isinstance(meta, dict):
        return None
    return meta.get("model") or None


def _replies(items):
    """Every assistant item, oldest first (a stable sort by ts)."""
    replies = [it for it in (items or [])
               if isinstance(it, dict) and it.get("role") == "assistant"]
    replies.sort(key=lambda i: i.get("ts", ""))
    return replies


def _blank():
    return {"segments": [], "turns": 0, "unrecorded": 0, "models": []}


def segments(items):
    """Consecutive replies by the same model fold into one stretch.

    Each stretch is {model, from, to, turns}; from/to are the first/last ts.
    """
    out = []
    for item in _replies(items):
        model = _model(item)
        ts = item.get("ts", "")
        if out and out[-1]["model"] == model:
            out[-1]["to"] = ts
            out[-1]["turns"] += 1
            continue
        out.append({"model": model, "from": ts, "to": ts, "turns": 1})
    return out


def _cursor(days):
    """The oldest ISO ts inside the window, or None for 'everything'."""
    try:
        days = int(days)
    except (TypeError, ValueError):
        return None
    if days <= 0:
        return None
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()


def timeline(journal, days=_DAYS_DEFAULT, channel=None):
    """The brain timeline over the journal's last `days`, one channel at a time.

    {segments, turns, unrecorded, models}: turns = total replies, unrecorded =
    replies whose model is None, models = distinct recorded models in the order
    they first carried a reply. A missing journal, or a broken one, reads empty.
    """
    if journal is None:
        return _blank()
    try:
        items = journal.items_since(_cursor(days))
    except Exception:
        return _blank()
    if channel:
        items = [it for it in (items or [])
                 if isinstance(it, dict) and it.get("channel") == channel]
    replies = _replies(items)
    models = []
    for item in replies:
        model = _model(item)
        if model is not None and model not in models:
            models.append(model)
    return {
        "segments": segments(replies),
        "turns": len(replies),
        "unrecorded": sum(1 for item in replies if _model(item) is None),
        "models": models,
    }
