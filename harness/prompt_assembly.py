"""Prompt assembly — S2 seam extracted from harness/agent.py (lines 752-931).

Verbatim move of the prompt-serialization surface: SDK content-block
serialization, the cached-tools prefix, image aging, and the trailing
cache_control breakpoint.

Prompt caching strategy (3 explicit breakpoints, see harness/memory.py for details):

  1. cache_control on the LAST tool definition
      → caches the `tools` prefix on its own.
      → survives changes to system[0] (unlikely but cheap insurance).

  2. cache_control on system[0] (the stable block built by MemoryManager)
      → caches tools + stable system as one prefix.

  3. cache_control on the LAST block of the LAST message (injected per-call)
      → caches the growing message history, advancing as conversation grows.
      → implemented via _attach_trailing_cache_control() to avoid mutating
        stored conversation state.

This module must not import harness.agent (no circular imports); the only
dependency beyond the stdlib is harness.tools, imported lazily inside
_build_cached_tools exactly as it was in the agent.
"""

from __future__ import annotations

__all__ = [
    "_serialize_content",
    "_build_cached_tools",
    "_IMAGE_LIVE_WINDOW",
    "_IMAGE_BLOCK_TYPES",
    "_image_age_placeholder",
    "_is_human_message",
    "_current_turn_start",
    "_age_out_stale_images",
    "_attach_trailing_cache_control",
]


def _serialize_content(content):
    """Convert SDK ContentBlock objects to plain dicts for reliable serialization."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        serialized = []
        for block in content:
            if hasattr(block, "model_dump"):
                d = block.model_dump(exclude_none=True)
                # Belt to the emitter's braces: an empty reply must never be
                # PERSISTED as an empty text block either (see
                # _strip_empty_text_blocks).
                if isinstance(d, dict) and d.get("type") == "text" \
                        and not str(d.get("text") or "").strip():
                    continue
                serialized.append(d)
            elif isinstance(block, dict):
                if block.get("type") == "text" \
                        and not str(block.get("text") or "").strip():
                    continue
                serialized.append(block)
            else:
                text = str(block)
                if text.strip():
                    serialized.append({"type": "text", "text": text})
        return serialized
    if hasattr(content, "model_dump"):
        return content.model_dump(exclude_none=True)
    return str(content)


def _build_cached_tools(enabled=()) -> list[dict]:
    """Attach cache_control to the last tool so the tools prefix gets cached.

    Cache breakpoints themselves are free — they only affect what gets
    hashed into a cache entry. Placing one on the last tool means the
    entire `tools` array forms its own cache prefix, which survives
    unchanged across every call (tools never change at runtime).
    """
    # Stateless / no-palace mode: filter palace tools out entirely so the agent
    # isn't offered memory it's been told to forget.
    # Rare tools are shelved behind more_tools until a turn switches them on.
    from .tools import advertised_tool_definitions
    defs = advertised_tool_definitions(enabled)
    if not defs:
        return []
    cached = [dict(t) for t in defs]
    cached[-1] = {**cached[-1], "cache_control": {"type": "ephemeral"}}
    return cached


# THE FADING SIGHT: an image block living in the live thread is re-sent to the
# API on EVERY call for the life of the conversation — a looked-at screenshot
# costs its bytes (or its flat 800-token estimate) on every turn, long after it
# is relevant. Beyond a small recent window, replace the payload with a short
# text placeholder naming the attachment. The journal keeps the full record;
# only the live thread is disciplined. Complements compaction (which strips only
# top-level images and misses the tool-result-nested shape these tools produce).
_IMAGE_LIVE_WINDOW = 4  # messages whose images stay live (~the last turn or two)
_IMAGE_BLOCK_TYPES = ("image", "image_url", "input_image")


def _image_age_placeholder(block: dict) -> dict:
    """The honest text that replaces an aged-out image payload."""
    src = block.get("source") or block.get("image_url") or {}
    if isinstance(src, str):
        media = "image"
    else:
        media = src.get("media_type") or src.get("type") or "image"
    return {
        "type": "text",
        "text": (
            f"[{media} seen earlier in this conversation — no longer re-sent to "
            f"save context; the full record is retained in the journal]"
        ),
    }


def _is_human_message(msg) -> bool:
    """A user message that is not purely tool_result blocks (i.e. a real turn)."""
    if not isinstance(msg, dict) or msg.get("role") != "user":
        return False
    content = msg.get("content")
    if isinstance(content, str):
        return True
    if not isinstance(content, list):
        return False
    return any(not (isinstance(b, dict) and b.get("type") == "tool_result") for b in content)


def _current_turn_start(messages: list) -> int:
    """Index of the human message that opened the current turn (0 if none)."""
    for idx in range(len(messages) - 1, -1, -1):
        if _is_human_message(messages[idx]):
            return idx
    return 0


def _age_out_stale_images(messages: list, keep_recent: int = _IMAGE_LIVE_WINDOW) -> int:
    """Age out image payloads older than the last ``keep_recent`` messages.

    Walks the message list and, for every message beyond the recent window,
    replaces each image block — at the top level of a content list AND nested
    inside a ``tool_result`` (where the look/generate tools put them) — with a
    short text placeholder. Images in the most recent ``keep_recent`` messages
    are left intact, so the mind can still see what it just looked at.

    Idempotent (a replaced block is text and is skipped next time), cheap, and
    never raises. Mutates ``messages`` in place. Returns the number of image
    payloads aged out.
    """
    if not messages:
        return 0
    aged = 0
    # The window is counted in MESSAGES, but one agentic turn adds two per
    # tool round (tool_use + tool_result). Counted alone, an image the human
    # attached THIS turn aged out after two tool calls -- mid-turn, while the
    # mind was still working on it (2026-10-01: a field report's two Edge
    # screenshots vanished on the 4th API call of the turn that was about them). So the
    # cutoff never reaches past the start of the CURRENT human turn.
    cutoff = min(max(0, len(messages) - keep_recent), _current_turn_start(messages))
    for idx in range(cutoff):
        msg = messages[idx]
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for j, block in enumerate(content):
            if not isinstance(block, dict):
                continue
            if block.get("type") in _IMAGE_BLOCK_TYPES:
                content[j] = _image_age_placeholder(block)
                aged += 1
            elif block.get("type") == "tool_result":
                inner = block.get("content")
                if isinstance(inner, list):
                    for k, ib in enumerate(inner):
                        if isinstance(ib, dict) and ib.get("type") in _IMAGE_BLOCK_TYPES:
                            inner[k] = _image_age_placeholder(ib)
                            aged += 1
    return aged


def _attach_trailing_cache_control(messages: list) -> list:
    """Return a shallow copy of `messages` with cache_control on the last block.

    The stored `messages` list is left untouched — we only attach cache_control
    to the version sent to the API. This way the persistent conversation
    history in self.conversations never contains cache_control markers
    (which would complicate serialization / history display).

    If the last message's content is:
      - a list of blocks: add cache_control to the last block (most common).
      - a plain string: wrap it in a text block with cache_control.
      - empty/malformed: return messages unchanged.
    """
    if not messages:
        return messages

    out = list(messages)
    last = out[-1]
    content = last.get("content")

    if isinstance(content, list) and content:
        new_content = list(content[:-1]) + [
            {**content[-1], "cache_control": {"type": "ephemeral"}}
        ]
        out[-1] = {**last, "content": new_content}
    elif isinstance(content, str):
        out[-1] = {
            **last,
            "content": [
                {
                    "type": "text",
                    "text": content,
                    "cache_control": {"type": "ephemeral"},
                }
            ],
        }
    return out
