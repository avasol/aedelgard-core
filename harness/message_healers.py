"""The Message Healers — pure, in-place repairs of a conversation message list.

These are the guards that run on the same beat just before EVERY API call
(see ``MindAgent._respond_inner``): they walk the live ``messages`` list
and remove the shapes a provider rejects with a 400, so one bad turn can never
poison the channel for every turn after it.

Nothing here talks to a provider, a journal or a store: each helper takes the
message list, mutates it in place, and returns how many repairs it made
(``0`` = the list was already valid). Cheap, idempotent, never raises.

  * ``_sanitize_tool_pairs`` — a ``tool_use`` block with no matching
    ``tool_result`` ("tool_use ids were found without tool_result blocks").
  * ``_strip_orphan_tool_results`` — the REVERSE: a ``tool_result`` whose
    parent ``tool_use`` is gone ("unexpected tool_use_id found in tool_result
    blocks").
  * ``_strip_empty_text_blocks`` — an empty-or-whitespace text block ("text
    content blocks must be non-empty").

Extracted from ``harness/agent.py`` to keep that module under its code-health
line ceiling. ``harness/agent.py`` re-exports every public name below, so the
live call sites and the tests that import them from the agent keep working
unchanged.
"""


def _contains_tool_use(msg: dict) -> bool:
    """Check if an assistant message contains tool_use blocks."""
    content = msg.get("content", [])
    if not isinstance(content, list):
        return False
    return any(
        isinstance(b, dict) and b.get("type") == "tool_use"
        for b in content
    )


def _contains_tool_result(msg: dict) -> bool:
    """Check if a user message contains tool_result blocks."""
    content = msg.get("content", [])
    if not isinstance(content, list):
        return False
    return any(
        isinstance(b, dict) and b.get("type") == "tool_result"
        for b in content
    )


#: What an empty tool_result becomes. NEVER delete the block — an unanswered
#: tool_use is the other recurring 400 ("tool_use ids were found without
#: tool_result blocks"). A truthful placeholder keeps the pairing honest.
_EMPTY_TOOL_RESULT = "(the command produced no output)"


def _sanitize_tool_pairs(messages: list) -> int:
    """Repair orphaned tool_use blocks so the message list is always API-valid.

    The Anthropic API requires every assistant `tool_use` block to be answered
    by a `tool_result` block (same id) in the IMMEDIATELY following user
    message. If a turn crashes mid-cascade — the assistant tool_use message is
    persisted but the tool_result message never gets appended — the channel
    history is left poisoned, and EVERY subsequent turn 400s with
    "tool_use ids were found without tool_result blocks".

    This walks the list and guarantees the invariant by synthesizing error
    tool_results for any orphaned tool_use id:
      - if the next message is a tool_result user message missing some ids,
        the missing ones are appended to it.
      - if the next message is NOT a tool_result user message (or there is no
        next message — orphan at the tail), a synthetic user tool_result
        message is inserted right after the assistant message.

    Mutates `messages` in place. Returns the number of repairs made (0 = the
    list was already valid). Cheap, idempotent, runs before every API call.
    """
    repairs = 0
    i = 0
    while i < len(messages):
        msg = messages[i]
        if msg.get("role") != "assistant" or not _contains_tool_use(msg):
            i += 1
            continue

        # Collect the tool_use ids this assistant message demands answers for.
        wanted_ids = [
            b["id"]
            for b in msg["content"]
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("id")
        ]

        nxt = messages[i + 1] if i + 1 < len(messages) else None
        if nxt is not None and nxt.get("role") == "user" and _contains_tool_result(nxt):
            # Next message answers SOME ids; fill in any that are missing.
            answered = {
                b.get("tool_use_id")
                for b in nxt["content"]
                if isinstance(b, dict) and b.get("type") == "tool_result"
            }
            for tid in wanted_ids:
                if tid not in answered:
                    nxt["content"].append({
                        "type": "tool_result",
                        "tool_use_id": tid,
                        "content": "[recovered] This tool call did not complete "
                                   "(the turn was interrupted). No result was captured.",
                        "is_error": True,
                    })
                    repairs += 1
        else:
            # No tool_result message follows — orphan. Insert a synthetic one.
            synthetic = {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": tid,
                        "content": "[recovered] This tool call did not complete "
                                   "(the turn was interrupted). No result was captured.",
                        "is_error": True,
                    }
                    for tid in wanted_ids
                ],
            }
            messages.insert(i + 1, synthetic)
            repairs += len(wanted_ids)
        i += 1

    return repairs


def _strip_orphan_tool_results(messages: list) -> int:
    """Repair the REVERSE orphan: a user ``tool_result`` block whose matching
    ``tool_use`` is absent from the immediately-preceding assistant message.

    The Anthropic API rejects this with::

        messages.N.content.K: unexpected tool_use_id found in tool_result
        blocks: <id>. Each tool_result block must have a corresponding
        tool_use block in the previous message.

    This happens when history trimming or an interrupted/rebuilt cascade drops
    (or reorders) the parent assistant ``tool_use`` message while its child
    ``tool_result`` survives. ``_sanitize_tool_pairs`` only fixes the forward
    direction (tool_use without tool_result); this fixes the reverse.

    For each user message containing tool_result blocks, we compute the set of
    valid parent ids = the tool_use ids in the IMMEDIATELY-preceding assistant
    message. Any tool_result whose id is not in that set is an orphan and is
    removed. If stripping empties the message, the message itself is dropped.

    Mutates ``messages`` in place. Returns the number of orphan tool_result
    blocks removed (0 = already valid). Cheap, idempotent.
    """
    removed = 0
    i = 0
    while i < len(messages):
        msg = messages[i]
        if msg.get("role") != "user" or not _contains_tool_result(msg):
            i += 1
            continue

        prev = messages[i - 1] if i > 0 else None
        valid_ids = set()
        if prev is not None and prev.get("role") == "assistant":
            for b in prev.get("content", []):
                if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("id"):
                    valid_ids.add(b["id"])

        content = msg.get("content", [])
        kept = []
        for b in content:
            if (
                isinstance(b, dict)
                and b.get("type") == "tool_result"
                and b.get("tool_use_id") not in valid_ids
            ):
                removed += 1
                continue
            kept.append(b)

        if not kept:
            # Whole message was orphan tool_results — drop it entirely.
            messages.pop(i)
            continue
        msg["content"] = kept
        i += 1

    return removed


def _strip_empty_text_blocks(messages: list) -> int:
    """Drop every empty-or-whitespace text block before an API call.

    THE EMPTY-TEXT WOUND (2026-11-05). A reply with no text and no tool_calls
    made the OpenAI-compatible provider path mint ``_NovaBlock(text="")`` as an
    empty-response sentinel. ``_serialize_content`` kept it (``exclude_none``
    drops None, never "") and it was appended to the live conversation buffer
    unvalidated. Nebius tolerates that shape; Anthropic does not:

        BadRequestError 400 "messages: text content blocks must be non-empty"

    An operator's switch to Anthropic died at its first API call because of one
    such block sitting 79 messages back. It had been minted ten times since
    2026-10-20. ``_sanitize_tool_pairs`` and ``_strip_orphan_tool_results`` both
    ran and both returned 0 — they guard orphan PAIRS only; nothing guarded
    empty text. This is that guard, and it runs on the same beat as its siblings.

    Surgical, because the tool-pair invariants are load-bearing:
      * a whitespace-only text block is removed;
      * an empty ``tool_result`` content is REPLACED with a placeholder, never
        deleted — deleting it would orphan the tool_use (the other recurring
        400);
      * a message whose content is emptied entirely is dropped.

    Idempotent, cheap, never raises. Mutates ``messages`` in place. Returns the
    number of blocks removed or repaired.
    """
    if not isinstance(messages, list):
        return 0
    touched = 0
    i = 0
    while i < len(messages):
        msg = messages[i]
        if not isinstance(msg, dict):
            i += 1
            continue
        content = msg.get("content")
        if isinstance(content, str):
            i += 1
            continue
        if not isinstance(content, list):
            i += 1
            continue

        kept = []
        changed = False
        for block in content:
            if not isinstance(block, dict):
                kept.append(block)
                continue
            if block.get("type") == "text":
                if str(block.get("text") or "").strip():
                    kept.append(block)
                else:
                    touched += 1
                    changed = True
                continue
            if block.get("type") == "tool_result":
                inner = block.get("content")
                if isinstance(inner, str):
                    if not inner.strip():
                        block = {**block, "content": _EMPTY_TOOL_RESULT}
                        touched += 1
                        changed = True
                elif isinstance(inner, list):
                    inner_kept = []
                    for ib in inner:
                        if isinstance(ib, dict) and ib.get("type") == "text" \
                                and not str(ib.get("text") or "").strip():
                            touched += 1
                            continue
                        inner_kept.append(ib)
                    if len(inner_kept) != len(inner):
                        if inner_kept:
                            block = {**block, "content": inner_kept}
                        else:
                            block = {**block, "content": _EMPTY_TOOL_RESULT}
                        changed = True
                kept.append(block)
                continue
            kept.append(block)

        if not kept:
            # every block was already counted as it was dropped
            messages.pop(i)
            continue
        if changed:
            msg["content"] = kept
        i += 1
    return touched
