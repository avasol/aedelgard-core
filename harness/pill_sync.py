"""CROSS-SURFACE PILLS — one group, every surface, the first tap wins.

A pill group (the buttons a turn renders under its question) used to live inside
whichever surface built it, so the Tower, Discord and the Edge widget could each
retire the SAME question — the second tap answering what a user had already
answered, at the price of a second turn. This is the one registry they share:
the first tap retires the group, every later tap is told the settled truth.

- One ACTIVE group per channel ("tower" by default); a new group supersedes the
  unsettled one and announces that, so stale cards are struck out everywhere.
- First tap wins, under an RLock; a duplicate tap returns the settled truth
  (already_settled=True) rather than an error. A freeform reply to the turn
  settles the group too: outcome="freeform", choice=None.
- A tap for a group this process never saw ("unknown") or a legacy button with
  no id ("legacy") is ACCEPTED — a restart must not strand a live question —
  but retires nothing, since nothing here is open.
- Settled records stay readable for CLOSED_RETAIN_S (10 minutes), pruned on
  read. Listeners run OUTSIDE the lock and their exceptions are swallowed.
- Stdlib only (threading, time, uuid, re); no UI, no SDK.
"""
from __future__ import annotations

import re
import threading
import time
import uuid

CLOSED_RETAIN_S = 600.0
_PREFIX = "pill:"                       # pill:<index> | pill:<group id>:<index>
_INDEX_RE = re.compile(r"^\d+$")

_LOCK = threading.RLock()
# channel -> live group {"id", "channel", "options", "created_at"}.
_active: dict[str, dict] = {}
# group id -> settled record (see _retire).
_settled: dict[str, dict] = {}
_listeners: list = []


def on_settled(fn) -> None:
    """Subscribe ``fn(event)`` to every settle. Safe to call twice."""
    if not callable(fn):
        return
    with _LOCK:
        if fn not in _listeners:
            _listeners.append(fn)


def off_settled(fn) -> None:
    """Unsubscribe ``fn``; an unknown listener is ignored, not an error."""
    with _LOCK:
        if fn in _listeners:
            _listeners.remove(fn)


def reset() -> None:
    """Forget every group, every settled record and every listener."""
    with _LOCK:
        _active.clear()
        _settled.clear()
        _listeners.clear()


def _emit(event) -> None:
    """Tell every listener one group settled; a broken listener is ignored."""
    if not event:
        return
    with _LOCK:
        listeners = list(_listeners)
    for fn in listeners:
        try:
            fn(dict(event))          # a copy: a listener cannot edit the truth
        except Exception:
            continue


def _option_at(options, index):
    """The label at ``index`` in ``options``, else None when it cannot resolve."""
    try:
        i = int(index) if index is not None else -1
    except (TypeError, ValueError):
        return None
    return options[i] if options and 0 <= i < len(options) else None


def _retire(group, outcome: str, choice, surface) -> dict:
    """Freeze ``group`` as a settled record. The caller holds the lock."""
    record = {"id": group["id"], "channel": group["channel"],
              "options": list(group["options"]), "outcome": outcome,
              "choice": choice, "surface": surface,
              "created_at": group["created_at"], "settled_at": time.time()}
    if _active.get(group["channel"]) is group:
        _active.pop(group["channel"], None)
    _settled[group["id"]] = record
    return record


def _result(accepted: bool, already_settled: bool, record) -> dict:
    """The one answer shape every surface reads back from a claim."""
    return {"accepted": accepted, "already_settled": already_settled,
            "id": record.get("id"), "choice": record.get("choice"),
            "surface": record.get("surface"),
            "outcome": record.get("outcome")}


def register_group(options, *, channel: str = "tower",
                   group_id: str | None = None) -> str:
    """Open a pill group on ``channel``; returns its id ("" for no options).

    An empty option list is not a question: nothing is registered and the
    current group is left alone. An unsettled group is superseded
    (``outcome="superseded"``) and announced outside the lock.
    """
    opts = [str(o) for o in (options or [])]
    if not opts:
        return ""
    with _LOCK:
        prior = _active.get(channel)
        superseded = _retire(prior, "superseded", None, None) if prior else None
        gid = str(group_id) if group_id else uuid.uuid4().hex
        _settled.pop(gid, None)      # an explicit id re-opens, never collides
        _active[channel] = {"id": gid, "channel": channel, "options": opts,
                            "created_at": time.time()}
    _emit(superseded)
    return gid


def active_group(channel: str = "tower") -> dict | None:
    """The group still waiting on ``channel``, or None when there is none."""
    with _LOCK:
        group = _active.get(channel)
        if not group:
            return None
        return {"id": group["id"], "channel": group["channel"],
                "options": list(group["options"]),
                "created_at": group["created_at"]}


def claim(group_id, *, choice=None, index=None, surface: str = "tower") -> dict:
    """Settle a group from one tap; the first tap wins, later taps are told so.

    ``choice`` names the tapped option, or ``index`` is looked up against the
    group's options instead. An id this process never saw, or a legacy button
    carrying no id, is accepted but retires nothing.
    """
    gid = "" if group_id is None else str(group_id)
    event = None
    with _LOCK:
        settled = _settled.get(gid) if gid else None
        if settled is not None:
            return _result(False, True, settled)
        group = next((g for g in _active.values() if gid and g["id"] == gid),
                     None)
        if group is None:
            picked = (choice if choice is not None
                      else _option_at(None, index))
            return {"accepted": True, "already_settled": False, "id": gid,
                    "choice": picked, "surface": surface,
                    "outcome": "legacy" if not gid else "unknown"}
        picked = choice if choice is not None else _option_at(
            group.get("options"), index)
        event = _retire(group, "chosen", picked, surface)
        answer = _result(True, False, event)
    _emit(event)
    return answer


def settle_for_freeform(channel: str = "tower", *,
                        surface: str = "tower") -> dict | None:
    """Retire ``channel``'s group because a human typed, not tapped.

    Returns the settled record (``outcome="freeform"``, ``choice=None``), or
    None when nothing was waiting.
    """
    event = None
    with _LOCK:
        group = _active.get(channel)
        if group is not None:
            event = _retire(group, "freeform", None, surface)
    if event is None:
        return None
    _emit(event)
    return dict(event)


def settled_view(channel: str = "tower") -> list[dict]:
    """Recently settled groups on ``channel``, oldest first, pruned at 10 min."""
    with _LOCK:
        stamp = time.time()
        for gid in [k for k, rec in _settled.items()
                    if stamp - rec.get("settled_at", stamp) >= CLOSED_RETAIN_S]:
            _settled.pop(gid, None)
        return [dict(rec) for rec in _settled.values()
                if rec.get("channel") == channel]


def state_view(channel: str = "tower") -> dict:
    """``{"active": ..., "settled": [...]}`` — everything a surface renders."""
    return {"active": active_group(channel), "settled": settled_view(channel)}


def parse_custom_id(custom_id) -> tuple:
    """Read ``pill:2`` → ``(None, 2)``; ``pill:<gid>:2`` → ``(<gid>, 2)``.

    None for anything that is not a pill button (``approve:1``, empty text, a
    missing or non-numeric index), so a surface can skip it quietly.
    """
    if not custom_id:
        return None
    text = str(custom_id).strip()
    if not text.startswith(_PREFIX):
        return None
    parts = text[len(_PREFIX):].split(":")
    if len(parts) == 1:
        gid, idx_text = None, parts[0]
    elif len(parts) == 2:
        gid, idx_text = (parts[0] or None), parts[1]
    else:
        return None
    return (gid, int(idx_text)) if _INDEX_RE.match(idx_text) else None
