"""THE VOLATILE TAIL (docs/SPEC_volatile_tail.md) — Lean Prompt, step 1.

The dynamic text (compass banner, palace wake-up, daily logs, clock) no longer
sits in ``system`` ahead of the conversation — where it invalidated the whole
cached prefix on every new turn. Instead it rides the turn's opening user
message as one extra text block, in the API copy only, byte-identical for
every provider call of that turn's cascade, and never stored.

This module is the pure seam: no agent state, no I/O, no mutation of inputs.
"""
from __future__ import annotations

import copy
import os

__all__ = [
    "TAIL_HEADER",
    "enabled",
    "prepare_messages",
    "strip_tool_breakpoints",
]

# The header states plainly who wrote the block. Origin honesty: the model must
# never mistake body-authored context for the user's own words.
TAIL_HEADER = (
    "[Body context: written by the body at the start of this turn, "
    "not by the user]\n\n"
)

_EPHEMERAL = {"type": "ephemeral"}


def enabled() -> bool:
    """Whether the volatile tail is on. Read at call time, never cached."""
    return os.environ.get("AEDELGARD_VOLATILE_TAIL", "1") != "0"


def _normalise_content(content):
    """Return a list-of-blocks view of ``content`` (str -> one text block).

    Non-list, non-str content is returned untouched.
    """
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if isinstance(content, list):
        return content
    return content


def _breakpoint_last_block(message: dict) -> None:
    """Attach an ephemeral cache_control to the message's last real block."""
    content = _normalise_content(message.get("content"))
    if isinstance(content, list) and content and isinstance(content[-1], dict):
        content[-1]["cache_control"] = dict(_EPHEMERAL)
    message["content"] = content


def prepare_messages(messages: list, opener_index, tail_text: str,
                     anchor_index=None) -> list:
    """Build the API copy of ``messages`` carrying the volatile tail.

    Rules (docs/SPEC_volatile_tail.md §4–7):
      * opener: its last real block gets a breakpoint, then the tail block
        ``{"type":"text","text":TAIL_HEADER+tail_text}`` is appended;
      * anchor (only when ``0 <= anchor_index < opener_index``): its last block
        gets a breakpoint;
      * the last message's last block gets a breakpoint (if the opener IS the
        last message, that is the tail block itself);
      * ``opener_index`` is ``None`` or out of range -> the tail goes on the last
        message;
      * string content of the touched messages is normalised to text blocks.

    Never mutates ``messages`` or anything inside it.
    """
    msgs = copy.deepcopy(messages)
    n = len(msgs)
    if not n:
        return msgs

    if opener_index is None or not (0 <= opener_index < n):
        opener = n - 1
    else:
        opener = opener_index

    if (anchor_index is not None and 0 <= anchor_index < opener
            and anchor_index < n):
        _breakpoint_last_block(msgs[anchor_index])

    _breakpoint_last_block(msgs[opener])
    opener_blocks = _normalise_content(msgs[opener].get("content"))
    if not isinstance(opener_blocks, list):
        opener_blocks = []
    opener_blocks.append({"type": "text", "text": TAIL_HEADER + tail_text})
    msgs[opener]["content"] = opener_blocks

    _breakpoint_last_block(msgs[n - 1])
    return msgs


def strip_tool_breakpoints(tools: list) -> list:
    """Copies of ``tools`` with every ``cache_control`` removed.

    When the tail is on, ``system[0]`` already covers tools + system in the
    cache prefix, so no tool definition may carry its own breakpoint.
    """
    if not tools:
        return []
    return [
        {k: v for k, v in tool.items() if k != "cache_control"}
        if isinstance(tool, dict) else tool
        for tool in tools
    ]
