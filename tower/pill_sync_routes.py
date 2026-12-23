"""CROSS-SURFACE PILLS — the route-side seam the Tower and the Edge share.

``harness.pill_sync`` owns the registry: which group is live, which tap settled
it, and that the first tap wins. This module owns the few decisions both
surfaces must make the SAME way, so they cannot drift apart:

- ``owner_aliases`` — which journal channels are the operator's own words, so
  the Tower and the Edge show ONE history instead of one per surface;
- ``claim_or_settle_inbound`` — what an inbound message does to the live group:
  a tap settles its own group, typed text retires whatever was still open;
- ``finish_owner_turn`` — how a finished owner turn opens the next group and
  mirrors itself to every surface (one turn, every screen);
- ``edge_unseen_settled`` — which settled groups the Edge has not been told
  about yet, so each settled record is delivered exactly once.

No Flask here: only helpers a route composes. Stdlib + harness only.
"""
from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from harness import pills, pill_sync
from harness.channel_owners import Owners
from harness.response_status import present

OWNER_EXT = "aedelgard-discord"   # the extension the operator pairs on Discord
TOWER_CHANNEL = "tower"
JOURNAL_DAYS = 14


def owner_aliases(data_root) -> set[str]:
    """Every journal channel that is the operator's OWN conversation.

    The paired Discord conversation id and its ``dm:<sender>`` alias join the
    Tower channel, so a message typed in a Discord DM shows up in the Tower and
    on the Edge — one operator, one history. Falls back to reading the owners
    file directly when the migration module offers no helper.
    """
    aliases = {TOWER_CHANNEL}
    root = Path(data_root) if data_root is not None else None
    if root is None:
        return aliases
    try:
        from harness import channel_migration
        helper = getattr(channel_migration, "owner_channel_aliases", None)
        if callable(helper):
            found = helper(root)
            if found:
                return {str(a) for a in found} | aliases
    except Exception:
        pass
    try:
        owners = Owners(root)
        conv = owners.conv_for(OWNER_EXT)
        if conv:
            aliases.add(str(conv))
        for row in owners.bound(OWNER_EXT):
            if isinstance(row, dict) and row.get("conv") and row.get("sender") is not None:
                aliases.add(f"dm:{row.get('sender')}")
    except Exception:
        pass
    return aliases


def claim_or_settle_inbound(message, pill_group_id, *, surface, channel=TOWER_CHANNEL):
    """A tap settles its own group; typed text retires whatever was still open.

    Returns the claim result for a tap (``accepted`` False means another
    surface already answered — the caller must NOT run a turn), and None when
    the message was freeform and merely retired a waiting group.
    """
    if pill_group_id:
        return pill_sync.claim(pill_group_id, choice=message, surface=surface)
    pill_sync.settle_for_freeform(channel, surface=surface)
    return None


def already_settled(result) -> bool:
    """True when ``result`` came back from a claim another surface had closed."""
    return bool(result) and not result.get("accepted", True)


def _takes_kw(fn, name) -> bool:
    """True when ``fn`` accepts ``name`` (or **kwargs). Duck-typed hubs."""
    import inspect
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == name or p.kind is p.VAR_KEYWORD for p in params)


def _turn_hub(agent, scheduler):
    return getattr(scheduler, "hub", None) or getattr(agent, "channels", None)


async def _end_owner_turn_best_effort(hub, turn_id, origin_surface) -> None:
    end = getattr(hub, "end_owner_turn", None)
    if not callable(end):
        return
    try:
        await end(turn_id, origin_surface=origin_surface)
    except Exception:
        pass


async def begin_owner_turn(agent, scheduler, user_text, *, origin_surface,
                           turn_id="") -> str:
    """Mark an owner turn live at its START. Best-effort; never the turn."""
    hub = _turn_hub(agent, scheduler)
    start = getattr(hub, "start_owner_turn", None)
    if not callable(start):
        return str(turn_id or "")
    try:
        return await start(user_text, origin_surface=origin_surface,
                           turn_id=turn_id) or ""
    except Exception:
        return str(turn_id or "")


def begin_owner_turn_sync(agent, scheduler, user_text, *, origin_surface,
                          turn_id="") -> str:
    """``begin_owner_turn`` for a blocking route: ask the live loop, never raise."""
    coro = begin_owner_turn(agent, scheduler, user_text,
                            origin_surface=origin_surface, turn_id=turn_id)
    try:
        loop = getattr(scheduler, "_loop", None)
        if loop is not None and loop.is_running():
            return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=30) or ""
        return asyncio.run(coro) or ""
    except Exception:
        return str(turn_id or "")


async def abort_owner_turn(agent, scheduler, turn_id="", *,
                           origin_surface="") -> None:
    """Mark an owner turn finished on an error/abort path. Best-effort."""
    hub = _turn_hub(agent, scheduler)
    await _end_owner_turn_best_effort(hub, turn_id, origin_surface)


def abort_owner_turn_sync(agent, scheduler, turn_id="", *,
                          origin_surface="") -> None:
    """``abort_owner_turn`` for a blocking route: never raise."""
    coro = abort_owner_turn(agent, scheduler, turn_id,
                            origin_surface=origin_surface)
    try:
        loop = getattr(scheduler, "_loop", None)
        if loop is not None and loop.is_running():
            asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=30)
            return
        asyncio.run(coro)
    except Exception:
        return


async def finish_owner_turn(agent, scheduler, user_text, reply_text, *,
                            origin_surface, turn_id="") -> str:
    """Open the next pill group for a fresh reply, then mirror the turn out.

    Returns the group id the surfaces should tag their buttons with ("" when
    the reply asked no question). The hub mirrors the SAME turn to every
    channel that carries it, and may hand back its own group id.
    """
    _seal_grid_follow_up(agent, user_text, reply_text)
    clean, options = pills.split(reply_text)
    gid = ""
    if pills.enabled() and options:
        gid = pill_sync.register_group(options, channel=TOWER_CHANNEL)
    hub = _turn_hub(agent, scheduler)
    if hub and hasattr(hub, "mirror_owner_turn"):
        try:
            if turn_id and not _takes_kw(hub.mirror_owner_turn, "turn_id"):
                # A spy without ``turn_id`` still needs the turn closed out.
                await _end_owner_turn_best_effort(hub, turn_id, origin_surface)
                mirrored = await hub.mirror_owner_turn(
                    user_text, reply_text, origin_surface=origin_surface,
                    pill_group_id=gid or None)
            elif _takes_kw(hub.mirror_owner_turn, "turn_id"):
                mirrored = await hub.mirror_owner_turn(
                    user_text, reply_text, origin_surface=origin_surface,
                    pill_group_id=gid or None, turn_id=turn_id)
            else:
                mirrored = await hub.mirror_owner_turn(
                    user_text, reply_text, origin_surface=origin_surface,
                    pill_group_id=gid or None)
        except Exception:
            # Mirroring is a convenience, never the turn: a hub that cannot
            # carry the message must not turn a finished reply into an error.
            return gid
        gid = mirrored or gid
    return gid


def _seal_grid_follow_up(agent, user_text, reply_text) -> None:
    """THE ANSWER GRID: a reply to a submitted grid is sealed as its follow-up."""
    try:
        from harness import ask_grid
        root = Path(agent.memory.memory_dir).parent
        ask_grid.after_turn(root, user_text, reply_text)
    except Exception:
        pass  # filing is a convenience, never the turn


def finish_owner_turn_sync(agent, scheduler, user_text, reply_text, *,
                           origin_surface, turn_id="") -> str:
    """``finish_owner_turn`` for a blocking route: ask the live loop, never raise."""
    coro = finish_owner_turn(agent, scheduler, user_text, reply_text,
                             origin_surface=origin_surface, turn_id=turn_id)
    try:
        loop = getattr(scheduler, "_loop", None)
        if loop is not None and loop.is_running():
            return asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=30) or ""
        return asyncio.run(coro) or ""
    except Exception:
        return ""


def edge_unseen_owner_turn(edge_state, hub) -> dict | None:
    """The owner-turn transition the Edge has not been handed yet, or None.

    The last-seen sequence lives on the Edge state, so one poll delivers a
    ``running: True`` (or ``False``) transition and the next poll is a clean
    204. Turns that ORIGINATED on Edge are skipped - the widget runs them itself.
    """
    active = getattr(hub, "active_owner_turn", None) if hub is not None else None
    if not callable(active):
        return None
    try:
        cur = active()
    except Exception:
        return None
    if not isinstance(cur, dict):
        return None
    if cur.get("surface") == "edge":
        return None
    seq = cur.get("seq")
    if seq is None:
        return None
    seen = edge_state.__dict__.get("_seen_owner_turn_seq")
    if seen == seq:
        return None
    edge_state.__dict__["_seen_owner_turn_seq"] = seq
    return {"running": bool(cur.get("running")),
            "surface": cur.get("surface") or "",
            "turn_id": cur.get("turn_id") or ""}


def edge_unseen_settled(edge_state, channel=TOWER_CHANNEL) -> list[dict]:
    """Settled pill records the Edge has not been handed yet — each exactly once.

    The seen set lives on the Edge state, so a poll that delivers a settlement
    is followed by an honest 204 instead of ten minutes of the same news.
    """
    seen = edge_state.__dict__.setdefault("_seen_pill_settled", set())
    fresh = []
    for record in pill_sync.settled_view(channel):
        rid = record.get("id")
        if not rid or rid in seen:
            continue
        seen.add(rid)
        fresh.append(record)
    return fresh


def journal_text(content) -> str:
    """A journal row's readable text: multimodal rows store a JSON block list."""
    text = content if isinstance(content, str) else str(content or "")
    if text[:1] != "[":
        return text
    try:
        blocks = json.loads(text)
    except Exception:
        return text
    if not isinstance(blocks, list):
        return text
    texts = [b.get("text", "") for b in blocks
             if isinstance(b, dict) and b.get("type") == "text"]
    return "\n".join(t for t in texts if t) or "[attachment]"


def edge_media_markers(display_text, item, state, host_url) -> str:
    """Attach signed ``[IMG]``/``[AUDIO]`` markers for the media a reply carried."""
    media_ids = (item.get("meta") or {}).get("media") or []
    if not media_ids or not getattr(state, "media_dirs", None):
        return display_text
    from harness import edge as edge_mod
    from harness import media
    mem = Path(state.media_dirs[0]).parent
    lines = []
    for mid in media_ids:
        try:
            rec = media.get(mem, mid)
        except Exception:
            rec = None
        if not rec or rec.get("kind") not in ("image", "audio"):
            continue
        url = host_url + "/api/edge/file/" + edge_mod.sign_file(
            state.token, mid, time.time(), ttl=600)
        lines.append(("[IMG]:" if rec["kind"] == "image" else "[AUDIO]:") + url)
    if not lines:
        return display_text
    return display_text + "\n" + "\n".join(lines)


def edge_history_messages(agent, state, host_url, aliases=None,
                          days=JOURNAL_DAYS) -> list[dict]:
    """The Edge's thread: the operator's own conversation, whichever surface.

    Reads the last ``days`` day-files, collapses duplicate timestamps, honours
    ``[conversation cleared]`` events, keeps only the owner's channels and
    returns the tail in the widget's shape.
    """
    wanted = set(aliases or ()) | {TOWER_CHANNEL}
    items = []
    today = datetime.now(timezone.utc).date()
    for back in range(days - 1, -1, -1):
        items.extend(agent.journal.read_day(
            (today - timedelta(days=back)).isoformat()))
    items.sort(key=lambda i: i.get("ts", ""))
    seen = set()
    messages = []
    for it in items:
        # Filter by channel BEFORE deduplicating: a `github` row must never hide
        # a `tower` row that shares its exact timestamp.
        if it.get("channel") not in wanted:
            continue
        role = it.get("role")
        content = it.get("content")
        rid = it.get("id")
        try:
            hash(content)
            ckey = content
        except TypeError:
            ckey = json.dumps(content, sort_keys=True, default=str)
        key = (rid, it.get("ts", ""), role, ckey) if rid \
            else (it.get("ts", ""), role, ckey)
        if key in seen:
            continue
        seen.add(key)
        if role == "event":
            if content == "[conversation cleared]":
                messages = []
            continue
        if role not in ("user", "assistant"):
            continue
        text = journal_text(content if content is not None else "")
        if role == "assistant":
            from harness import ask_grid
            clean = ask_grid.as_plain(text)
            display_text = present(clean, agent)
            display_text = edge_media_markers(display_text, it, state, host_url)
        else:
            display_text = text
        messages.append({"role": "gal" if role == "assistant" else "usr",
                         "text": text, "display_text": display_text, "time": ""})
    # IN-FLIGHT TURN: show the operator's message the instant a turn starts.
    hub = getattr(agent, "channels", None)
    active = None
    fn = getattr(hub, "active_owner_turn", None)
    if callable(fn):
        try:
            active = fn()
        except Exception:
            active = None
    if isinstance(active, dict) and active.get("running") and active.get("user_text"):
        ut = active["user_text"]
        if (not messages or messages[-1].get("role") != "usr"
                or messages[-1].get("text") != ut):
            messages.append({"role": "usr", "text": ut,
                             "display_text": ut, "time": ""})
    return messages[-40:]


def edge_done_media(done, agent, state, host_url) -> dict:
    """Add this turn's saved media to the Edge's done frame, signed and linked."""
    recs = (getattr(agent, "last_media", None) or {}).get(TOWER_CHANNEL)
    if not isinstance(recs, list) or not recs:
        return done
    from harness import edge as edge_mod
    items, lines = [], []
    for rec in recs:
        if not isinstance(rec, dict) or not rec.get("id"):
            continue
        url = host_url + "/api/edge/file/" + edge_mod.sign_file(
            state.token, rec["id"], time.time(), ttl=600)
        kind = rec.get("kind")
        items.append({"id": rec["id"], "kind": kind, "url": url})
        if kind == "image":
            lines.append("[IMG]:" + url)
        elif kind == "audio":
            lines.append("[AUDIO]:" + url)
    if items:
        done["media"] = items
        done["v"] = done["v"] + "\n" + "\n".join(lines)
        done["display_v"] = done["display_v"] + "\n" + "\n".join(lines)
    return done


def settled_note(record) -> str:
    """The one line a retired card shows: what was chosen, and where."""
    choice = str(record.get("choice") or "").strip() or "answered"
    surface = str(record.get("surface") or "").strip() or "elsewhere"
    return f"\u2713 {choice} \u00b7 via {surface}"
