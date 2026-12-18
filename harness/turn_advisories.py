"""SEAM S1 — THE TURN ADVISORIES (harness/turn_advisories.py)

Extracted verbatim from harness/agent.py (lines 549-750). This module holds the
token estimator and the advisory renderers for a turn: the rough per-message
token estimate that retention decisions ride on, the trim receipt and its
recovery advisory, the smaller-steps nudge after a max_tokens truncation, the
honest stop for a refusal / unknown stop_reason, the transient-nudge stripper,
and the ceiling / budget / context-warning resolvers.

ZERO circular imports on harness.agent: this module imports only stdlib and
harness.context_ceiling, so harness.agent can import it (and re-export every
name below) without the two ever forming a cycle. Every function is a pure
function of its arguments (plus env vars) exactly as it was in agent.py — no
behaviour was changed in the move.
"""

from __future__ import annotations

import os

from . import context_ceiling as _context_ceiling  # THE MEASURED CEILING

# Context-window warning tiers (verbatim from harness/agent.py).
WARN_TIER_ATTENTION = "attention"  # 90%
WARN_TIER_URGENT = "urgent"        # 95%

# The literal marker every transient output-limit nudge carries. Kept as a
# module-level constant so a future stripper/renderer pair cannot drift apart.
_OUTPUT_LIMIT_NUDGE_PREFIX = "[SYSTEM:OUTPUT-LIMIT]"

# The default output-ceiling an escalation may reach (AGENT_MAX_TOKENS_CEILING
# overrides it) — named here so the resolver has no bare magic number.
_MAX_TOKENS_CEILING_DEFAULT = 32_000


def _estimate_msg_tokens(msg) -> int:
    """Rough token estimate for one API-format message.

    Text: JSON length / 4 (4 chars ≈ 1 token).
    Images: each base64 image_url / image block is counted as a FLAT
    800 tokens regardless of actual size — the real cost is billed by
    pixel-area by the API, but for RETENTION decisions (should this
    message be kept?) a fixed cost avoids the pathological case where
    a single screenshot drives the JSON-char estimate into the millions
    and triggers an immediate trim of the entire history.

    Deliberately cheap — retention decisions need the right order of
    magnitude, not tokenizer precision. Never raises."""
    try:
        import json as _json, re as _re
        # Serialize to JSON but replace base64 image data with a fixed
        # sentinel so the char-count isn't dominated by raw image bytes.
        raw = _json.dumps(msg, default=str)
        # Strip base64 data URLs: "data:image/...;base64,<payload>"
        stripped = _re.sub(r'data:image/[^;]+;base64,[A-Za-z0-9+/=]+',
                           'IMAGE_PLACEHOLDER', raw)
        # Also strip bare base64 blocks (Anthropic vision API format):
        # ""data":"<long-base64>"" inside image source blocks
        stripped = _re.sub(r'"data":\s*"[A-Za-z0-9+/=]{100,}"',
                           '"data": "IMAGE_PLACEHOLDER"', stripped)
        text_tokens = max(1, len(stripped) // 4)
        # Each IMAGE_PLACEHOLDER in stripped = one image removed.
        # Flat cost: 800 tokens ≈ medium-resolution screenshot (vision pricing).
        image_tokens = stripped.count('IMAGE_PLACEHOLDER') * 800
        return text_tokens + image_tokens
    except Exception:
        return max(1, len(str(msg)) // 4)


def _build_trim_receipt(tag: str, batch_dir, count: int) -> dict:
    """THE UNBROKEN THREAD (v0.21.0): a trim receipt — everything a future
    turn needs to recover dropped content by TARGETED READ, not expedition."""
    from pathlib import Path as _P
    from datetime import datetime as _dt, timezone as _tz
    now = _dt.now(_tz.utc)
    return {
        "tag": tag,
        "count": count,
        "archive_file": str(_P(batch_dir) / f"{_P(batch_dir).name}.md"),
        "journal_day": now.strftime("%Y-%m-%d"),
        "at": now.strftime("%H:%M UTC"),
    }


def _render_recovery_advisory(receipt) -> str:
    """Render the post-trim advisory. Rich dict receipts (routine trims) name
    exact readable paths — closing the race between trim and mine. Legacy
    string tags (max_tokens recovery path) keep the original wording."""
    if isinstance(receipt, dict):
        return (
            f"[SYSTEM:TRIM-RECEIPT] At {receipt['at']} a routine token-budget "
            f"trim dropped {receipt['count']} earlier message(s) from this "
            f"conversation. Their verbatim text is readable RIGHT NOW — no "
            f"search required: (1) archive file `{receipt['archive_file']}` "
            f"(read_file works even if mining hasn't finished); (2) journal "
            f"day-file `memory/journal/{receipt['journal_day']}.jsonl`. Mined "
            f"drawers (may lag by seconds) are under palace tag "
            f"`{receipt['tag']}`. If the user references content you cannot "
            f"see, PREFER these receipt paths over exploratory searching."
        )
    return (
        f"[SYSTEM:POST-RECOVERY-ADVISORY] An earlier max_tokens "
        f"cascade in this channel trimmed/reset the conversation. "
        f"The pre-incident exchange was archived to the palace. "
        f"If the user references earlier content you cannot see, "
        f"recall it with `palace_search` — the archive is filed "
        f"under channel tag `{receipt}`."
    )


def _render_max_tokens_advisory(max_tokens: int, tool_name: str = "") -> str:
    """The smaller-steps nudge injected after a max_tokens truncation.

    A max_tokens stop means the ANSWER ran long — not that the context is
    full. The recovery is therefore behavioural, not destructive: keep the
    history, tell the model to emit smaller steps, retry. This string is
    delivered as a same-channel USER turn (never a system block), so the
    frozen prefix stays byte-stable for thinking preservation + cache.
    """
    where = f" while emitting `{tool_name}`" if tool_name else ""
    return (
        f"[SYSTEM:OUTPUT-LIMIT] Your previous response was cut off at the "
        f"output ceiling ({max_tokens} tokens){where}. The conversation is "
        f"INTACT — nothing was lost. Continue, but emit SMALLER STEPS: patch "
        f"instead of rewriting whole files, split large writes into several "
        f"calls, and finish this response more compactly."
    )


def _block_field(block, name: str, default=None):
    """Read one field of a content block in EITHER shape it arrives in.

    A block is an SDK `ContentBlock` object on the live API path and a plain
    dict once `_serialize_content()` has run (replay, journal, tests). The
    attribute read comes first and is unchanged from agent.py; the mapping
    read is the additive half — same answer for objects, and no longer a
    silent '' for the dicts the body itself produces."""
    value = getattr(block, name, None)
    if value is not None:
        return value
    get = getattr(block, "get", None)
    if callable(get):
        return get(name, default)
    return default


def _truncated_tool_name(content) -> str:
    """Best-effort name of the tool that was mid-emission when the output
    ceiling hit — for the advisory only. '' when the truncation was text."""
    try:
        for b in content or []:
            if _block_field(b, "type") == "tool_use":
                return _block_field(b, "name") or ""
    except Exception:
        pass
    return ""


def _render_honest_stop(reason: str, tool_name: str = "", partial: str = "") -> str:
    """THE HONEST STOP (2026-09-30): the reply for a stop_reason the loop cannot
    continue from -- a provider `refusal`, or any reason it does not know.

    Before this, such a stop fell through `while True` and called the API again
    at once: the half-emitted tool_use was patched by _sanitize_tool_pairs as
    "interrupted", the mind was never told a refusal happened (it guessed
    max_tokens and promoted a scar on that false premise), and nothing bounded
    the loop if the refusal repeated. Now: nothing from the stopped reply is
    executed, nothing is retried automatically, the history is kept, and the
    real reason is named -- to the human and, via history, to the mind.
    """
    where = f" while writing `{tool_name}`" if tool_name else ""
    if reason == "refusal":
        what = f"The provider stopped my reply with a refusal{where}."
    else:
        what = f"My reply ended with a stop reason I cannot continue from ({reason!r}){where}."
    note = (
        f"\u26a0\ufe0f *({what} Nothing from that step was executed or written, "
        "and I did not retry it automatically. The conversation is intact. I can "
        "rephrase or split the step, or you can tell me how to proceed.)*"
    )
    return f"{partial}\n\n{note}" if partial else note


def _strip_output_limit_nudges(messages: list) -> int:
    """Remove any injected [SYSTEM:OUTPUT-LIMIT] user turns from history.

    These nudges are transient scaffolding, not conversation: left in place
    they (a) accumulate one per retry and (b) put user turns back-to-back,
    which Anthropic merges but stricter seams (Gemini role alternation) may
    reject. Called before re-injecting a fresh nudge so at most ONE is ever
    present, and on the success path once the retry has landed. Returns the
    number removed."""
    n = 0
    keep = []
    for m in messages:
        c = m.get("content")
        if (m.get("role") == "user" and isinstance(c, str)
                and _OUTPUT_LIMIT_NUDGE_PREFIX in c):
            n += 1
            continue
        keep.append(m)
    if n:
        messages[:] = keep
    return n


def _resolve_max_tokens_ceiling(model: str) -> int:
    """The output ceiling a max_tokens recovery may escalate TO (once).

    An escalation cap, not a default: the goal is that a too-tight
    AGENT_MAX_TOKENS stops recurring without unbounded growth. Override via
    AGENT_MAX_TOKENS_CEILING. Cross-provider safe — all our providers accept
    well above this, and the Bedrock path clamps to its own limit anyway.
    """
    env = os.environ.get("AGENT_MAX_TOKENS_CEILING")
    if env and env.isdigit():
        return int(env)
    return _MAX_TOKENS_CEILING_DEFAULT


def _resolve_history_token_budget(context_window: int, model: str | None = None) -> int:
    """How many estimated tokens of conversation history to KEEP.

    THE MEASURED KEEP (v0.20.0): retention used to be count-based
    (max_messages=100 every turn) — token-blind. One tool-heavy coding
    cascade is 20-40 messages, so the working window covered ~3 turns while
    98% of a 1M-token context sat unused, and same-day content silently left
    the window. Retention now trims on a TOKEN budget instead.

    Default 150k, override via AGENT_HISTORY_TOKEN_BUDGET. Clamped to 70% of
    the model's context window (headroom for system prompt + tools + output)
    and to a floor of 8192 so pathological configs cannot starve the mind.
    THE MEASURED CEILING (harness/context_ceiling.py): with `model` and an
    Aedelsten row, the ceiling sits under the model's price step, or at a
    share of its real window.
    """
    return _context_ceiling.budget(context_window, model)[0]


def _format_context_warning(pct: int, tier: str, tokens_used: int, window: int) -> str:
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
