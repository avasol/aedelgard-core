"""Seam S3 — fallback history fit & dropped-slice archival.

Extracted from ``harness/agent.py`` lines 1748-1891 (the
``_prepare_fallback_history`` / ``_record_fallback_capacity`` /
``_stage_fallback_archive`` / ``_flush_fallback_archive`` /
``_on_fallback_success`` / ``_archive_trim_slice`` /
``_archive_dropped_slice`` methods), with ``self`` promoted to an explicit
first argument.

Every function takes the live agent as ``agent`` and calls back into it BY
ATTRIBUTE (``agent._stage_fallback_archive``, ``agent._archive_dropped_slice``,
``agent.journal``, ``agent._fallback_archive_stage``, ``agent._fallback_archived``)
so the existing monkeypatch hooks keep working unchanged.

Agent helpers (``_estimate_msg_tokens``, ``_resolve_context_window``,
``_resolve_history_token_budget``, ``_context_ceiling``, ``_contains_tool_result``,
``_build_trim_receipt``) are imported lazily INSIDE the functions: ``harness.agent``
may re-export this seam, so a module-level import would close the cycle at import
time.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging

log = logging.getLogger("aedelgard")

# The live agent carries its per-channel staging dict as
# `_fallback_archive_stage`; harness stubs and bare objects may expose the
# same map as `_pending_fallback_archive`. Both names are honoured so the seam
# can be driven without constructing a whole MindAgent.
_LIVE_STAGE_ATTR = "_fallback_archive_stage"
_PENDING_STAGE_ATTR = "_pending_fallback_archive"


def _stage_store(agent) -> dict:
    """The agent's per-channel staging map: channel_id -> dropped slice."""
    store = getattr(agent, _LIVE_STAGE_ATTR, None)
    if isinstance(store, dict):
        return store
    store = getattr(agent, _PENDING_STAGE_ATTR, None)
    if isinstance(store, dict):
        return store
    store = {}
    setattr(agent, _LIVE_STAGE_ATTR, store)
    return store


def _archived_store(agent) -> dict:
    """The agent's per-channel dedupe map: channel_id -> {prefix identity}."""
    store = getattr(agent, "_fallback_archived", None)
    if isinstance(store, dict):
        return store
    store = {}
    setattr(agent, "_fallback_archived", store)
    return store


def _slice_identity(dropped: list):
    """The content identity of a dropped prefix, or None if it can't be hashed.

    The same digest the seam hashed at stage time, computed from the slice
    itself so the staging map can hold the plain slice.
    """
    try:
        return hashlib.sha256(
            json.dumps(dropped, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
    except Exception:
        return None


def prepare_fallback_history(agent, provider, model, history, *, system, tools,
                             max_tokens, channel_id):
    """Estimated pre-dispatch guard; never split a tool exchange to fit."""
    from .agent import (
        _contains_tool_result,
        _context_ceiling,
        _estimate_msg_tokens,
        _resolve_context_window,
        _resolve_history_token_budget,
    )
    resolver = getattr(agent, "capacity_resolver", None)
    capacity = (resolver(model, provider.name) if resolver else
                _resolve_context_window(model, provider.name))
    fixed = _estimate_msg_tokens(system) + _estimate_msg_tokens(tools) + max_tokens
    hard_available = capacity - fixed - 1024
    available = min(_resolve_history_token_budget(capacity, model), hard_available)
    if available <= 0:
        raise ValueError("Destination context cannot accommodate fixed prompt and output allowance")
    from harness import inflight as _inflight
    sizes = [_estimate_msg_tokens(m) for m in history]
    # FIT ONCE PER RUNG (THE MEASURED CEILING): while the history up to the
    # last cut is unchanged, reuse it, so every call of the turn reads the same
    # cached prefix instead of a front that moves on each call.
    memo = agent.__dict__.setdefault("_ladder_cuts", {})
    key = (channel_id, getattr(provider, "name", None), model)
    held = memo.get(key)
    if (held and held[0] < len(history) and sum(sizes[held[0]:]) <= hard_available
            and _context_ceiling.fingerprint(history[:held[0] + 1]) == held[1]):
        return history[held[0]:]
    total = sum(sizes)
    soft = available if total <= available else _context_ceiling.low_water(available)
    cut, prepared = _inflight.fit_fallback_history(
        history, sizes, soft, hard_available, _contains_tool_result
    )
    memo.pop(key, None)
    if cut:
        agent._stage_fallback_archive(history[:cut], channel_id)
        if len(prepared) == len(history) - cut:
            memo[key] = (cut, _context_ceiling.fingerprint(history[:cut + 1]))
        log.info("Ladder fit (%s %s): ~%d -> ~%d est. tokens (ceiling %d, low-water %d), "
                 "cut %d message(s)", getattr(provider, "name", "?"), model, total,
                 sum(_estimate_msg_tokens(m) for m in prepared), available, soft, cut)
    return prepared


def record_fallback_capacity(agent, provider, model):
    """Publish capacity only for the provider that actually answered."""
    from .agent import _resolve_context_window, _resolve_history_token_budget
    resolver = getattr(agent, "capacity_resolver", None)
    capacity = resolver(model, provider.name) if resolver else _resolve_context_window(model, provider.name)
    agent.context_window = capacity
    agent.history_token_budget = _resolve_history_token_budget(capacity, model)


def stage_fallback_archive(agent, dropped: list, channel_id: str | None) -> None:
    """PURE: remember a slice to archive IF the forthcoming call lands.

    Called from `prepare_fallback_history`, which runs per rung attempt of
    every API call — writing durable memory here is the I-017 wound. The
    write happens in `flush_fallback_archive`, on success only.
    """
    if not dropped or channel_id is None:
        return
    # The staged value is the slice itself (a defensive copy); its content
    # identity is derived at commit time, so the map stays a plain
    # channel_id -> dropped-slice slot that thread-state resets can pop.
    _stage_store(agent)[channel_id] = list(dropped)


def flush_fallback_archive(agent, channel_id: str | None) -> None:
    """Commit a staged slice once a call has LANDED. At most once per prefix.

    Idempotent on (channel, prefix identity): the same dropped prefix is
    never archived twice, however many API calls re-derive it.
    """
    if channel_id is None:
        return
    dropped = _stage_store(agent).pop(channel_id, None)
    if not dropped:
        return
    identity = _slice_identity(dropped)
    if identity is not None:
        seen = _archived_store(agent).setdefault(channel_id, set())
        if identity in seen:
            return
        # Bounded: a long-lived channel must not accumulate identities
        # forever. Prefixes at the ceiling are few and stable, so a cap
        # this high never loses a live one in practice.
        if len(seen) >= 256:
            seen.clear()
        seen.add(identity)
    # The live agent's trim-path name delegates to `_archive_dropped_slice`,
    # which owns the automated-channel guard; bare stubs may carry only the
    # latter, so fall back to it rather than lose the archive.
    trim_path = getattr(agent, "_archive_trim_slice", None)
    if callable(trim_path):
        trim_path(dropped, channel_id)
    else:
        archive_trim_slice(agent, dropped, channel_id)


def on_fallback_success(agent, provider, model, channel_id: str | None = None) -> None:
    """A rung answered: publish its capacity, then commit the staged archive."""
    record_fallback_capacity(agent, provider, model)
    flush_fallback_archive(agent, channel_id)


def archive_trim_slice(agent, dropped: list, channel_id: str | None) -> None:
    """Archive the slice of messages about to be dropped by routine trim.

    The trim-path name for :func:`archive_dropped_slice`, which owns the
    automated-channel guard so every dropped-slice caller shares it.
    """
    agent._archive_dropped_slice(channel_id, dropped)


def trim_history(agent, messages: list, max_messages: int | None = None,
                 channel_id: str | None = None,
                 archive_before_trim: bool = False) -> None:
    """Trim conversation history, preserving tool_use/tool_result pairs.

    THE MEASURED KEEP: the routine per-turn call is TOKEN-budget-driven, not
    count-driven. Messages are kept until their estimated tokens exceed
    ``agent.history_token_budget`` (default 150k, AGENT_HISTORY_TOKEN_BUDGET,
    clamped to 70% of the context window), with ``agent.history_max_messages``
    (default 1000) as a memory-bound ceiling. An explicit `max_messages`
    preserves legacy COUNT mode (the max_tokens recovery cascade, 50 then 20).

    The Anthropic API requires every assistant tool_use block to have a
    matching user tool_result block, so we trim from the front and walk
    forward to a boundary that starts with a plain user message.
    `archive_before_trim` archives the slice about to be dropped (and sets a
    post-recovery advisory) before it goes. SAFETY: never trims to fewer than
    1 message. Agent helpers are imported lazily to avoid an import cycle.
    """
    from .turn_advisories import _estimate_msg_tokens
    from .message_healers import _contains_tool_result
    from . import compaction as _compaction
    from . import context_ceiling as _context_ceiling
    try:
        from .bridge import build_bridge as _build_trim_bridge, inject_bridge as _inject_trim_bridge
    except Exception:
        _build_trim_bridge = _inject_trim_bridge = None

    if max_messages is not None:
        # Legacy count mode (recovery cascade): keep at most max_messages.
        if len(messages) <= max_messages:
            return
        cut = len(messages) - max_messages
    else:
        budget, hard_cap = getattr(agent, "history_token_budget", 150_000), getattr(agent, "history_max_messages", 1000)
        sizes = [_estimate_msg_tokens(m) for m in messages]
        _before = sum(sizes)
        sizes, total = _compaction.maybe_auto_compact_for_trim(messages, sizes, _before, budget, _estimate_msg_tokens)
        if total != _before:   # the history was rewritten: say so in the record
            try:
                agent.journal.append("event", "[context auto-compacted]", channel=channel_id,
                                     meta={"tokens_before": _before, "tokens_after": total})
            except Exception as e:
                log.warning(f"Auto-compact: journal event failed: {e}")
        if total <= budget and len(messages) <= hard_cap:
            return
        # THE MEASURED CEILING: cut DEEP, to the low-water mark, so the next
        # turns append to a stable cached prefix instead of trimming again.
        target = _context_ceiling.low_water(budget)
        cut, remaining = 0, total
        while cut < len(messages) - 1 and remaining > target:
            remaining -= sizes[cut]
            cut += 1
        # Enforce the hard message ceiling too.
        if len(messages) - cut > hard_cap:
            cut = len(messages) - hard_cap
        if cut <= 0:
            return
        log.info(
            f"Token-budget trim: history ~{total} est. tokens > ceiling "
            f"{budget}; cutting {cut} of {len(messages)} messages from the front "
            f"toward low-water {target}"
        )

    # Walk forward from the cut point to a safe boundary: where we start with a
    # plain user message (not a tool_result, not an assistant message).
    safe_cut = None
    scan = cut
    while scan < len(messages):
        msg = messages[scan]
        if msg.get("role") == "user" and _contains_tool_result(msg):
            scan += 1
            continue
        if msg.get("role") == "assistant":
            scan += 1
            continue
        safe_cut = scan
        break

    if safe_cut is not None and safe_cut < len(messages):
        if safe_cut > 0:
            dropped_slice = messages[:safe_cut]
            if archive_before_trim:
                agent._archive_trim_slice(dropped_slice, channel_id)
            del messages[:safe_cut]
            # Continuity bridge: a local (zero-API) summary of the dropped
            # slice, injected at the head so the mind carries context across the
            # cut. Only the ROUTINE token-mode trim bridges — the max_tokens
            # recovery cascade (count mode) must shrink decisively.
            if max_messages is None and _build_trim_bridge is not None:
                bridge = _build_trim_bridge(dropped_slice)
                if bridge:
                    messages[:] = _inject_trim_bridge(messages, bridge)
            log.info(f"Trimmed conversation to {len(messages)} messages (cut {safe_cut} from front), "
                     f"~{sum(_estimate_msg_tokens(m) for m in messages)} est. tokens after")
        return

    # --- FALLBACK: No safe cut found via scanning ---
    # The whole tail is tool_use/tool_result pairs: keep from the LAST plain
    # user message, or only the last message when there is none.
    log.warning(
        f"_trim_history: no safe cut found via scan (len={len(messages)}), "
        "using fallback — searching for last plain user message"
    )

    for i in range(len(messages) - 1, -1, -1):
        msg = messages[i]
        if msg.get("role") == "user" and not _contains_tool_result(msg):
            dropped_slice = messages[:i]
            if archive_before_trim and i > 0:
                agent._archive_trim_slice(dropped_slice, channel_id)
            del messages[:i]
            if max_messages is None and _build_trim_bridge is not None:
                bridge = _build_trim_bridge(dropped_slice)
                if bridge:
                    messages[:] = _inject_trim_bridge(messages, bridge)
            log.info(f"Fallback trim: kept from last plain user msg, now {len(messages)} messages")
            return

    # Absolute last resort: no plain user messages at all.
    last = messages[-1]
    messages.clear()
    messages.append(last)
    log.warning("Fallback trim: no plain user messages found, kept only last message")


def archive_dropped_slice(agent, channel_id: str | None, dropped: list) -> None:
    """Archive a dropped message slice, unless the channel is automated.

    Mirrors the max_tokens recovery path: fire-and-forget palace archive
    of the dropped slice, plus a post-recovery advisory so a later turn
    knows the lost exchange is recallable via palace_search. Automated
    channels (drone/heartbeat/reflection/steward and their trim_/413/
    max_tokens_ wrappers) are skipped — no archive task, no receipt tag,
    since archive_conversation would refuse them anyway and a receipt
    pointing at a directory that is never written is a dangling promise.
    Never raises — archiving must not break trimming.
    """
    from .agent import _build_trim_receipt
    if not dropped:
        return
    tag = f"trim_{channel_id or 'default'}"
    try:
        from . import palace
        excluded = palace.is_excluded_archive_channel(tag)
    except Exception as e:
        log.warning(f"Routine trim: palace archive queue failed: {e}")
        palace, excluded = None, True
    if not excluded:
        try:
            snapshot = list(dropped)  # defensive copy before del
            batch_dir = palace.plan_archive_dir(tag)
            asyncio.create_task(palace.archive_conversation(
                tag, snapshot, batch_dir=batch_dir, keep_readable=True))
            if channel_id is not None:
                # Rich receipt: recovery by targeted read, not expedition.
                agent._post_recovery_archive_tag[channel_id] = \
                    _build_trim_receipt(tag=tag, batch_dir=batch_dir,
                                        count=len(snapshot))
            log.info(
                f"Routine trim: queued palace archive of {len(snapshot)} "
                f"dropped message(s) (channel={channel_id}, tag={tag})"
            )
        except Exception as e:
            log.warning(f"Routine trim: palace archive queue failed: {e}")
    # TRIM MARKER: write a visible event into the journal so the chat UI
    # can render a divider at the exact point context left the window.
    try:
        agent.journal.append("event", "[context trimmed]",
                             channel=channel_id,
                             meta={"trim_count": len(dropped)})
    except Exception as e:
        log.warning(f"Routine trim: journal event failed: {e}")
