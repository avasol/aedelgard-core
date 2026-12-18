"""Context compaction — summarize old tool results to keep history lean.

Tool output is not filed in the MemPalace: it is not memory (upstream
MemPalace skips it too). A result already cut by THE SPILL (it carries a
`[SPILL <id>]` handle) is left alone: it is small, and a summary would lose
the handle.

Summarization rides the agent's own LLMProvider seam (harness/providers.py) —
it does NOT construct a private provider client. That means /compact never
requires external keys beyond what is dialed in; it asks whatever provider is
already live for a cheap, short completion.

To avoid running trims on expensive flagship brains (Opus, Fable, GPT-6,
Gemini Pro), compaction dynamically queries Aedelsten (`/v1/recommend?task=summarisation`)
for the lowest-cost active model under the active provider brand, with clean
static fallbacks if Aedelsten is offline. All provider adapters honour this
economy model passed to complete(model=...).
"""

import logging

from . import aedelsten
from . import spill
from . import summarize

log = logging.getLogger("aedelgard.compaction")

# Keep images in messages within the last N user turns. Beyond that, the visual
# context is usually moot and the base64 blob just burns tokens.
IMAGE_RETENTION_USER_TURNS = 3

# Tool results in the last N messages are kept verbatim. Older long ones get
# summarized.
TOOL_RESULT_FRESH_MESSAGES = 20

# Auto-compaction triggers when estimated tokens >= budget * trigger_ratio.
AUTO_COMPACT_TRIGGER_RATIO = 0.85
# Minimum characters for a tool_result block to be eligible for auto-compaction.
AUTO_COMPACT_MIN_RESULT_CHARS = 3000
# A rewrite breaks the cached prefix from the first changed message on, so
# auto-compaction only commits when it saves at least this many estimated
# tokens (or strips an old image). Below that it leaves history untouched.
AUTO_COMPACT_MIN_SAVED_TOKENS = 1000
# Fresh messages tail that is never touched by auto-compaction.
AUTO_COMPACT_FRESH_MESSAGES = TOOL_RESULT_FRESH_MESSAGES

# Static fallback economy models per provider brand when Aedelsten is unreachable.
_STATIC_ECONOMY_MODELS = {
    "anthropic": "claude-haiku-4-5-20251001",
    "openai": "gpt-5.6-luna",
    "gemini": "gemini-4-hydrogen",
    "google": "gemini-4-hydrogen",
    "bedrock": "amazon.nova-micro-v1:0",
    "bedrock-nova": "amazon.nova-micro-v1:0",
}

# Vendor prefixes for AGENT_HEARTBEAT_MODEL. When Aedelsten is unreachable we
# would rather reuse the operator's already-dialed heartbeat model than a
# hardcoded ID — but only if it belongs to the active brand, never cross-vendor.
_HEARTBEAT_MODEL_PREFIXES = {
    "anthropic": ("claude-",),
    "openai": ("gpt-", "o1", "o3", "o4"),
    "gemini": ("gemini-",),
    "google": ("gemini-",),
    "bedrock": ("amazon.nova",),
    "bedrock-nova": ("amazon.nova",),
}

_AEDELSTEN_PROVIDER_MAP = {
    "anthropic": "anthropic",
    "gemini": "google",
    "google": "google",
    "openai": "openai",
    "bedrock": "bedrock",
    "bedrock-nova": "bedrock",
}

_ECONOMY_MODEL_CACHE: dict[str, tuple[float, str]] = {}
_CACHE_TTL_SEC = 3600


def _same_vendor_heartbeat_model(prov: str) -> str | None:
    """Return AGENT_HEARTBEAT_MODEL if it belongs to `prov`'s vendor, else None.

    Only same-vendor reuse is allowed: an anthropic body must never be handed a
    Gemini model ID (or vice versa) as its economy fallback.
    """
    import os

    hb = (os.environ.get("AGENT_HEARTBEAT_MODEL") or "").strip()
    if not hb:
        return None
    prefixes = _HEARTBEAT_MODEL_PREFIXES.get(prov)
    if not prefixes:
        return None
    lowered = hb.lower()
    for prefix in prefixes:
        if lowered.startswith(prefix):
            return hb
    return None


def get_economy_summary_model(provider_name: str) -> str | None:
    """Resolve the lowest-cost model for conversation trims/summarization.
    Queries Aedelsten's recommendation engine (/v1/recommend?task=summarisation)
    with brand filtering, cached in-process for 1 hour, with graceful static
    fallback."""
    import time
    import urllib.request
    import json
    import os

    prov = (provider_name or "").lower()
    if prov not in _AEDELSTEN_PROVIDER_MAP:
        return None  # no invented cross-vendor economy model
    now = time.time()
    if prov in _ECONOMY_MODEL_CACHE:
        cached_ts, cached_mid = _ECONOMY_MODEL_CACHE[prov]
        if now - cached_ts < _CACHE_TTL_SEC:
            return cached_mid

    aedelsten_prov = _AEDELSTEN_PROVIDER_MAP.get(prov, prov)
    aedelsten_base = aedelsten.base_url()
    if aedelsten_base.endswith("/models"):
        aedelsten_base = aedelsten_base[:-len("/models")]
    rec_url = aedelsten_base if aedelsten_base.endswith("/recommend") else aedelsten_base + "/recommend"
    url = f"{rec_url}?task=summarisation&providers={aedelsten_prov}"

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Aedelgard-Compaction/1.0"})
        with urllib.request.urlopen(req, timeout=3) as resp:
            data = json.loads(resp.read().decode())
            ranked = data.get("ranked", [])
            eligible = [r for r in ranked if r.get("provider") == aedelsten_prov
                        and (r.get("model_id") or r.get("id"))]
            if eligible:
                chosen = eligible[0].get("model_id") or eligible[0]["id"]
                _ECONOMY_MODEL_CACHE[prov] = (now, chosen)
                log.info(f"Compaction: resolved economy model via Aedelsten: {prov} -> {chosen}")
                return chosen
    except Exception as exc:
        log.debug(f"Compaction: Aedelsten recommendation failed for {prov}: {exc}")

    # Aedelsten is unreachable. Prefer the operator's own heartbeat model when it
    # belongs to the same vendor — it is already dialed in and known to work —
    # before falling back to a hardcoded static economy ID. Cross-vendor IDs are
    # never borrowed.
    heartbeat_model = _same_vendor_heartbeat_model(prov)
    if heartbeat_model:
        log.info(f"Compaction: Aedelsten offline for {prov}; using same-vendor heartbeat model {heartbeat_model}")
        return heartbeat_model

    fallback = _STATIC_ECONOMY_MODELS.get(prov, "claude-haiku-4-5-20251001")
    _ECONOMY_MODEL_CACHE[prov] = (now, fallback)
    return fallback


def _is_spilled(content) -> bool:
    """A tool result THE SPILL already cut: it carries a `[SPILL <id>]` handle."""
    return isinstance(content, str) and spill.is_spilled(content)


def _is_user_turn(msg: dict) -> bool:
    """A real user turn — not a tool_result wrapper, which is also role=user."""
    if msg.get("role") != "user":
        return False
    content = msg.get("content")
    if isinstance(content, str):
        return True
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") in ("text", "image"):
                return True
    return False


async def compact_conversation(messages: list, provider, memory_dir=None) -> dict:
    """Compress conversation history.

    - Images in messages older than the last IMAGE_RETENTION_USER_TURNS user
      turns are replaced with a text placeholder.
    - Long tool_result blocks older than the last TOOL_RESULT_FRESH_MESSAGES
      are summarized via `provider.complete()` — the agent's own LLMProvider
      seam, NOT a private client. `provider` is the caller's live instance
      (e.g. `agent.provider`), so summarization always rides whatever brain
      is actually dialed in.
    """
    user_turn_idx = [i for i, m in enumerate(messages) if _is_user_turn(m)]
    if len(user_turn_idx) > IMAGE_RETENTION_USER_TURNS:
        image_retain_from = user_turn_idx[-IMAGE_RETENTION_USER_TURNS]
    else:
        image_retain_from = 0

    summarize_before = max(0, len(messages) - TOOL_RESULT_FRESH_MESSAGES)

    if image_retain_from == 0 and summarize_before == 0:
        return {
            "compacted_messages": messages,
            "tokens_before": 0,
            "tokens_after": 0,
            "compression_ratio": 1.0,
            "summaries_created": 0,
            "images_removed": 0,
        }

    summary_provider = provider
    pinned_summary_model = None
    # Resolve the current rung, never send an economy ID through a ladder
    # that may reinterpret it under another vendor or probe a different rung.
    if getattr(provider, "name", None) == "fallback":
        try:
            rung = provider._rungs[provider._active]
            summary_provider = rung.get()
            pinned_summary_model = getattr(rung, "model", None)
        except (AttributeError, IndexError):
            summary_provider = None
    provider_name = getattr(summary_provider, "name", "unknown")
    summarize_model = get_economy_summary_model(provider_name)
    if summarize_model is None:
        summarize_model = pinned_summary_model or getattr(summary_provider, "default_model", None)
    # Unknown/local endpoints without an explicit model retain verbatim output.

    summaries_created = 0
    images_removed = 0
    compacted = []

    for i, msg in enumerate(messages):
        strip_images_here = i < image_retain_from
        summarize_here = i < summarize_before

        if msg.get("role") == "user" and isinstance(msg.get("content"), list):
            new_content = []
            for block in msg["content"]:
                if (
                    strip_images_here
                    and summarize_model
                    and summary_provider is not None
                    and isinstance(block, dict)
                    and block.get("type") == "image"
                ):
                    new_content.append({
                        "type": "text",
                        "text": "[image removed — context compacted]",
                    })
                    images_removed += 1
                    continue

                if (
                    summarize_here
                    and summarize_model
                    and summary_provider is not None
                    and isinstance(block, dict)
                    and block.get("type") == "tool_result"
                    and len(block.get("content", "")) > 3000
                    and not _is_spilled(block.get("content"))
                ):
                    result_text = block["content"]
                    try:
                        summary_response = await summary_provider.complete(
                            model=summarize_model,
                            max_tokens=150,
                            system="",
                            tools=[],
                            messages=[
                                {
                                    "role": "user",
                                    "content": (
                                        f"Summarize this tool output in 1-2 sentences. "
                                        f"Preserve critical details (errors, file paths, counts). "
                                        f"Discard verbose scaffolding:\n\n{result_text}"
                                    )
                                }
                            ],
                        )
                        if memory_dir is not None:
                            from . import cost_ledger
                            cost_ledger.record_response(
                                memory_dir, summarize_model, provider_name,
                                summary_response, "compact")
                        summary = summary_response.content[0].text
                        new_content.append(
                            {
                                "type": "tool_result",
                                "tool_use_id": block.get("tool_use_id"),
                                "content": f"[SUMMARIZED] {summary}",
                            }
                        )
                        summaries_created += 1
                        log.info(
                            f"Summarized tool result: {len(result_text)} → {len(summary)} chars"
                        )
                    except Exception as e:
                        log.warning(f"Could not summarize tool result: {e}, keeping original")
                        new_content.append(block)
                else:
                    new_content.append(block)

            compacted.append({**msg, "content": new_content})
        else:
            compacted.append(msg)

    # Rough token estimate: 4 chars ≈ 1 token
    tokens_before = sum(len(str(m.get("content", ""))) // 4 for m in messages)
    tokens_after = sum(len(str(m.get("content", ""))) // 4 for m in compacted)
    ratio = tokens_after / tokens_before if tokens_before > 0 else 1.0

    return {
        "compacted_messages": compacted,
        "tokens_before": tokens_before,
        "tokens_after": tokens_after,
        "compression_ratio": ratio,
        "summaries_created": summaries_created,
        "images_removed": images_removed,
    }


def maybe_auto_compact(
    messages: list[dict],
    *,
    budget: int,
    estimate_tokens_fn=None,
    trigger_ratio: float = AUTO_COMPACT_TRIGGER_RATIO,
    fresh_messages: int = AUTO_COMPACT_FRESH_MESSAGES,
    min_chars: int = AUTO_COMPACT_MIN_RESULT_CHARS,
    min_saved_tokens: int = AUTO_COMPACT_MIN_SAVED_TOKENS,
) -> dict | None:
    """Pure-stdlib local automatic middle compaction.

    Returns None without mutating when budget <= 0 or tokens_before < int(budget * trigger_ratio);
    otherwise scans messages[:-fresh_messages] (protecting the last fresh_messages and keeping
    images in the last IMAGE_RETENTION_USER_TURNS real user turns), replacing large uncompacted
    string tool_result blocks (len >= min_chars, not already starting with '[SUMMARIZED]' or
    '[AUTO-COMPACTED') with `[AUTO-COMPACTED {orig_len} chars -> {sum_len} chars; summary only, original not in journal] {summary}`
    using harness.summarize.summarize(text, max_sentences=3) (with bounded head fallback <=600 chars
    if summarize returns empty or >900 chars), and replacing older base64 image blocks with
    {'type': 'text', 'text': '[image omitted by auto-compaction]'}.

    If compacted_blocks == 0 and images_removed == 0 return None. The rewrite is planned first and
    measured; when it strips no image and saves fewer than min_saved_tokens it is dropped (return
    None, messages untouched, cache stays warm). Otherwise mutate messages in place, log INFO with
    the real before and after estimates, and return {'tokens_before', 'tokens_after',
    'compacted_blocks', 'images_removed'}.
    Never raises.
    """
    try:
        if budget <= 0:
            return None

        # Estimate tokens before compaction
        if estimate_tokens_fn is not None:
            tokens_before = estimate_tokens_fn(messages)
        else:
            tokens_before = sum(len(str(m.get("content", ""))) // 4 for m in messages)

        # Check trigger threshold
        if tokens_before < int(budget * trigger_ratio):
            return None

        # Identify user turns for image retention
        user_turn_idx = [i for i, m in enumerate(messages) if _is_user_turn(m)]
        if len(user_turn_idx) > IMAGE_RETENTION_USER_TURNS:
            image_retain_from = user_turn_idx[-IMAGE_RETENTION_USER_TURNS]
        else:
            image_retain_from = 0

        # Messages before the fresh tail are candidates for compaction
        summarize_before = max(0, len(messages) - fresh_messages)

        compacted_blocks = 0
        images_removed = 0
        # Planned rewrites, index -> new content. Nothing is mutated until the
        # saving is known: a rewrite breaks the cached prefix from the first
        # changed message on, so it must buy something.
        rewrites: dict[int, list] = {}

        # Process each message
        for i, msg in enumerate(messages):
            strip_images_here = i < image_retain_from
            summarize_here = i < summarize_before
            content = msg.get("content")
            if not isinstance(content, list):
                continue

            new_content = []
            for block in content:
                if (
                    strip_images_here
                    and msg.get("role") == "user"
                    and isinstance(block, dict)
                    and block.get("type") == "image"
                    and isinstance(block.get("source"), dict)
                    and block["source"].get("type") == "base64"
                ):
                    new_content.append({
                        "type": "text",
                        "text": "[image omitted by auto-compaction]",
                    })
                    images_removed += 1
                elif (
                    summarize_here
                    and isinstance(block, dict)
                    and block.get("type") == "tool_result"
                    and isinstance(block.get("content"), str)
                    and len(block["content"]) >= min_chars
                    and not block["content"].startswith("[SUMMARIZED]")
                    and not block["content"].startswith("[AUTO-COMPACTED")
                    and not _is_spilled(block["content"])
                ):
                    result_text = block["content"]
                    # Use harness.summarize.summarize with max_sentences=3
                    summary = summarize.summarize(result_text, max_sentences=3)
                    # Bounded head fallback: if summarize returns empty or >900 chars, use first 600 chars
                    if not summary or len(summary) > 900:
                        summary = result_text[:600]
                    sum_len = len(summary)
                    orig_len = len(result_text)
                    new_content.append({
                        "type": "tool_result",
                        "tool_use_id": block.get("tool_use_id", "unknown"),
                        "content": f"[AUTO-COMPACTED {orig_len} chars -> {sum_len} chars; summary only, original not in journal] {summary}",
                    })
                    compacted_blocks += 1
                else:
                    new_content.append(block)

            if new_content != content:
                rewrites[i] = new_content

        if compacted_blocks == 0 and images_removed == 0:
            return None

        # Measure the history as it WOULD be, before touching it.
        planned = [{**m, "content": rewrites[i]} if i in rewrites else m
                   for i, m in enumerate(messages)]
        if estimate_tokens_fn is not None:
            tokens_after = estimate_tokens_fn(planned)
        else:
            tokens_after = sum(len(str(m.get("content", ""))) // 4 for m in planned)

        saved = tokens_before - tokens_after
        if images_removed == 0 and saved < min_saved_tokens:
            # Rewriting would cost a cold cache for (next to) nothing.
            log.info(
                f"Auto-compact skipped: {compacted_blocks} tool_result block(s) would save "
                f"~{saved} tokens ({tokens_before} -> {tokens_after}), under {min_saved_tokens}; "
                "history left as is so the cache stays warm"
            )
            return None

        for i, new_content in rewrites.items():
            messages[i]["content"] = new_content

        log.info(
            f"Auto-compact: {compacted_blocks} tool_result block(s), {images_removed} image(s) removed; "
            f"tokens {tokens_before} -> {tokens_after}"
        )

        return {
            "tokens_before": tokens_before,
            "tokens_after": tokens_after,
            "compacted_blocks": compacted_blocks,
            "images_removed": images_removed,
        }

    except Exception as e:
        log.warning(f"maybe_auto_compact failed: {e}")
        return None


def maybe_auto_compact_for_trim(
    messages: list[dict],
    sizes: list[int],
    total: int,
    budget: int,
    estimate_msg_fn,
) -> tuple[list[int], int]:
    """Helper for _trim_history(): runs maybe_auto_compact and recomputes sizes/total.

    Returns (new_sizes, new_total) tuple. If compaction didn't run, returns original sizes/total.
    """
    res = maybe_auto_compact(
        messages,
        budget=budget,
        # A real estimate both ways: a constant here made every log line read
        # "tokens X -> X" and hid what the rewrite actually saved.
        estimate_tokens_fn=lambda ms: total if ms is messages else sum(estimate_msg_fn(m) for m in ms),
    )
    if res is None:
        return sizes, total

    # Recompute sizes and total after compaction
    new_sizes = [estimate_msg_fn(m) for m in messages]
    new_total = sum(new_sizes)
    return new_sizes, new_total