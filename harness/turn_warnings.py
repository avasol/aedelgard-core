"""Seam S4: context-window and output-ceiling warning nudges.

Extracted verbatim from MindAgent._maybe_warn_context / _maybe_warn_output_ceiling
(harness/agent.py lines 1902-1992). harness/agent.py is untouched: its methods
still hold the inline bodies, and this module is the standalone home the
extraction moves them to (delegation is a separate change).

Both functions take the agent as their first argument (`agent`) and read the
same attributes the methods read off `self`:

    agent.context_warning_callback, agent.context_window,
    agent._last_warn_tier, agent.max_tokens, agent._output_ceiling_streak

`_format_context_warning` lives with the rest of the turn advisories
(harness/agent.py lines 736-750). It is imported lazily, inside the call, so
that this module never pulls in harness.agent at load time; that matters
because harness.agent is free to import this seam module in the other
direction. A local verbatim copy is the fallback for the case where
harness.agent cannot be imported at all (e.g. lightweight probes).
"""
from __future__ import annotations

import logging

log = logging.getLogger("aedelgard")

# Verbatim from harness/agent.py lines 122-124.
WARN_TIER_ATTENTION = "attention"  # 90%
WARN_TIER_URGENT = "urgent"        # 95%
_TIER_RANK = {WARN_TIER_ATTENTION: 1, WARN_TIER_URGENT: 2}


def _local_format_context_warning(pct: int, tier: str, tokens_used: int, window: int) -> str:
    """Verbatim copy of harness/agent.py lines 736-750 (fallback only)."""
    if tier == WARN_TIER_ATTENTION:
        return (
            f"📚 *Context window is at **{pct}%** "
            f"({tokens_used:,} / {window:,} tokens). "
            f"Still plenty sharp — but a quick `/compact` or `/new` would keep "
            f"future turns fast and cheap.*"
        )
    return (
        f"🔥 *Context window is at **{pct}%** "
        f"({tokens_used:,} / {window:,} tokens) — nearing the cliff where "
        f"responses risk truncation. Consider `/compact` or `/new` before the "
        f"next exchange.*"
    )


def _format_context_warning(pct: int, tier: str, tokens_used: int, window: int) -> str:
    """Use harness.agent's formatter when importable; else the local copy."""
    try:
        from harness.agent import _format_context_warning as _fmt
    except Exception:  # pragma: no cover — agent unimportable in this process
        return _local_format_context_warning(pct, tier, tokens_used, window)
    return _fmt(pct, tier, tokens_used, window)


async def maybe_warn_context(agent, response, channel_id: str):
    """Nudge the user toward /compact or /new when input context crosses
    90% or 95% of the model's context window. One nudge per tier crossing
    per channel; dropping below 90% clears the tracker so future crossings
    re-fire. Silent no-op if no callback is wired up.
    """
    if not agent.context_warning_callback or agent.context_window <= 0:
        return

    usage = getattr(response, "usage", None)
    if usage is None:
        return

    tokens = (
        getattr(usage, "input_tokens", 0) or 0
    ) + (
        getattr(usage, "cache_read_input_tokens", 0) or 0
    ) + (
        getattr(usage, "cache_creation_input_tokens", 0) or 0
    )
    if tokens <= 0:
        return

    pct = int(100 * tokens / agent.context_window)

    if pct >= 95:
        new_tier = WARN_TIER_URGENT
    elif pct >= 90:
        new_tier = WARN_TIER_ATTENTION
    else:
        # Below threshold — reset so future crossings re-warn
        agent._last_warn_tier.pop(channel_id, None)
        return

    last = agent._last_warn_tier.get(channel_id)
    if last is not None and _TIER_RANK[new_tier] <= _TIER_RANK[last]:
        # Already warned at this tier (or a higher one) — stay quiet
        return

    agent._last_warn_tier[channel_id] = new_tier
    msg = _format_context_warning(pct, new_tier, tokens, agent.context_window)
    try:
        await agent.context_warning_callback(channel_id, msg)
        log.info(f"Context warning fired ({new_tier}, {pct}%) for channel {channel_id}")
    except Exception as e:
        log.warning(f"Context warning callback failed: {e}")


async def maybe_warn_output_ceiling(agent, response, channel_id: str):
    """Warn when output_tokens repeatedly comes within 100 of max_tokens.

    Two consecutive near-ceiling outputs is the usual precursor to the
    max_tokens recovery cascade (trim → trim → hard_reset). Firing the
    warning gives the user a chance to /compact or steer toward brevity
    BEFORE the cascade starts eating conversation history. Silent no-op
    if no callback is wired up.
    """
    if not agent.context_warning_callback or agent.max_tokens <= 0:
        return
    usage = getattr(response, "usage", None)
    if usage is None:
        return
    out = getattr(usage, "output_tokens", 0) or 0
    if out == 0:
        return

    near_ceiling = out >= (agent.max_tokens - 100)
    streak = agent._output_ceiling_streak.get(channel_id, 0)

    if not near_ceiling:
        # Any response comfortably below the ceiling resets the streak
        agent._output_ceiling_streak.pop(channel_id, None)
        return

    streak += 1
    agent._output_ceiling_streak[channel_id] = streak

    # Fire the nudge exactly once per streak, at 2.
    if streak == 2:
        msg = (
            f"⚠️ **Output-ceiling streak.** Two responses in a row hit near "
            f"the `max_tokens` ceiling ({out}/{agent.max_tokens}). "
            f"A third near-ceiling response will start the recovery cascade "
            f"(trim → trim → hard reset), which archives to the palace but "
            f"breaks conversational flow. Consider `/compact` now, or steer "
            f"the agent toward more concise responses."
        )
        try:
            await agent.context_warning_callback(channel_id, msg)
            log.info(f"Output-ceiling warning fired for channel {channel_id} (streak={streak}, out={out})")
        except Exception as e:
            log.warning(f"Output-ceiling warning callback failed: {e}")
