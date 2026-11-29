"""Regression tests for the EMPTY-TEXT defect (harness/agent.py + harness/providers.py).

THE WOUND (2026-11-05, measured live): a reply with no text and no tool_calls made
the OpenAI-compatible path mint ``_NovaBlock(text="")`` as an empty-response
sentinel. ``_NovaBlock.model_dump()`` returns ``{"type": "text", "text": ""}``,
which ``_serialize_content`` KEPT (``exclude_none`` drops None, never ""), and
``agent.py`` appended it to the live conversation buffer unvalidated. Nebius
tolerated it; Anthropic does not:

    BadRequestError 400 — "messages: text content blocks must be non-empty"

Proven present in ``memory/cascades/2026-11-05.jsonl`` (msg 79, assistant,
block 0) and in 10 older cascade files from 2026-10-20 onward. The operator's
switch to Anthropic died at its first API call because of it. ``_sanitize_tool_pairs``
and ``_strip_orphan_tool_results`` both ran and both returned 0 — they guard
orphan PAIRS only; nothing guarded empty text.

TWO HALVES, both cut here:
  (1) THE HEALER — ``_strip_empty_text_blocks`` runs before every API call, so a
      buffer poisoned by an older brain is cleaned at the moment of the call.
  (2) THE EMITTER — the provider paths no longer mint an empty text block.

Pure functions over plain dicts + a fake content block — no network.
Run:
    python -m pytest tests/test_empty_text_blocks.py -q
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.agent import (
    _strip_empty_text_blocks,
    _serialize_content,
    _sanitize_tool_pairs,
)
from harness.providers import _NovaBlock


def _text(t):
    return {"type": "text", "text": t}


def _tool_use(tid="tu_1"):
    return {"type": "tool_use", "id": tid, "name": "x", "input": {}}


def _tool_result(tid="tu_1", content="ok"):
    return {"type": "tool_result", "tool_use_id": tid, "content": content}


def _assistant(*blocks):
    return {"role": "assistant", "content": list(blocks)}


def _user(*blocks):
    return {"role": "user", "content": list(blocks)}


def _empty_texts(messages):
    """Every empty-or-whitespace text block still present, as (msg_i, block_j)."""
    out = []
    for i, m in enumerate(messages):
        c = m.get("content")
        if isinstance(c, str) and not c.strip():
            out.append((i, "str"))
            continue
        if not isinstance(c, list):
            continue
        for j, b in enumerate(c):
            if isinstance(b, dict) and b.get("type") == "text" \
                    and not str(b.get("text") or "").strip():
                out.append((i, j))
    return out


# ---------------------------------------------------------------------------
# THE HEALER — the exact shape that killed the switch
# ---------------------------------------------------------------------------

def test_the_exact_wound_is_healed():
    """msg 79's shape: an empty text block sitting in an assistant reply."""
    messages = [
        _user("hello"),
        _assistant(_text("")),
        _user("still there?"),
    ]
    n = _strip_empty_text_blocks(messages)
    assert n == 1
    assert _empty_texts(messages) == []
    # The dialogue itself survives — only the empty block is gone. The
    # assistant message it emptied out has been dropped, so the two real
    # turns now sit adjacent.
    assert [m["content"] for m in messages] == [["hello"], ["still there?"]]


def test_whitespace_only_counts_as_empty():
    messages = [_assistant(_text("   ")), _assistant(_text("\n\t"))]
    assert _strip_empty_text_blocks(messages) == 2
    assert _empty_texts(messages) == []


def test_real_text_is_never_touched():
    messages = [_assistant(_text("a real answer"))]
    assert _strip_empty_text_blocks(messages) == 0
    assert messages[0]["content"][0]["text"] == "a real answer"


def test_empty_block_beside_tool_use_keeps_the_tool_use():
    """The dangerous case: dropping the WHOLE message would orphan the tool_use
    and resurrect 'tool_use ids found without tool_result'. Only the empty text
    block may go."""
    messages = [
        _assistant(_text(""), _tool_use("tu_1")),
        _user(_tool_result("tu_1")),
    ]
    _strip_empty_text_blocks(messages)
    assert [b["type"] for b in messages[0]["content"]] == ["tool_use"]
    # and the pairing the tool healers care about is still intact
    assert _sanitize_tool_pairs(messages) == 0


def test_a_message_emptied_entirely_is_dropped():
    messages = [_user("hi"), _assistant(_text("")), _user("bye")]
    n = _strip_empty_text_blocks(messages)
    assert len(messages) == 2
    assert n == 1
    assert [m["role"] for m in messages] == ["user", "user"]


def test_empty_tool_result_content_is_replaced_not_deleted():
    """An empty tool_result is a DIFFERENT 400 class ('text content blocks must
    be non-empty' fires on inner text too). Substituting keeps the callback
    honest; deleting it would orphan the tool_use."""
    messages = [
        _assistant(_tool_use("tu_1")),
        _user(_tool_result("tu_1", content="")),
    ]
    _strip_empty_text_blocks(messages)
    tr = messages[1]["content"][0]
    assert tr["type"] == "tool_result"
    assert tr["content"]  # non-empty now
    assert tr["tool_use_id"] == "tu_1"  # parent still addressable


def test_inner_text_block_of_a_tool_result_is_healed():
    messages = [
        _assistant(_tool_use("tu_1")),
        _user({"type": "tool_result", "tool_use_id": "tu_1",
               "content": [_text(""), _text("real output")]}),
    ]
    _strip_empty_text_blocks(messages)
    inner = messages[1]["content"][0]["content"]
    assert [b.get("text") for b in inner if b.get("type") == "text"] == ["real output"]


def test_idempotent_and_never_raises():
    messages = [_assistant(_text("")), _user(_tool_result("tu_x", ""))]
    first = _strip_empty_text_blocks(messages)
    second = _strip_empty_text_blocks(messages)
    assert first >= 1 and second == 0
    # hostile input must not raise
    assert _strip_empty_text_blocks(None) == 0
    assert _strip_empty_text_blocks([]) == 0
    assert _strip_empty_text_blocks([{"role": "user", "content": 17}]) == 0


def test_string_content_is_preserved_when_real():
    messages = [{"role": "assistant", "content": "word"}]
    assert _strip_empty_text_blocks(messages) == 0
    assert messages[0]["content"] == "word"


# ---------------------------------------------------------------------------
# THE EMITTER — an empty text block must never be MINTED in the first place
# ---------------------------------------------------------------------------

def test_nova_block_never_serializes_to_empty_text():
    """The sentinel itself is the root cause. Whatever the provider path does,
    a block whose text is empty must not reach the wire as a text block."""
    b = _NovaBlock(text="")
    d = b.model_dump()
    assert not (d.get("type") == "text" and not str(d.get("text") or "").strip()), \
        "an empty text block reached the wire — this is the exact 400 Anthropic refuses"


def test_serialize_content_drops_empty_text_blocks():
    """Belt to the emitter's braces: the storage step must not persist one either."""
    class _Blk:
        def __init__(self, t, text):
            self.type, self.text = t, text

        def model_dump(self, exclude_none=True):
            return {"type": self.type, "text": self.text}

    out = _serialize_content([_Blk("text", ""), _Blk("text", "real")])
    assert out == [{"type": "text", "text": "real"}]


def test_serialize_content_keeps_a_tool_use_untouched():
    class _Blk:
        def __init__(self, t):
            self.type = t
            self.id, self.name, self.input = "tu_1", "x", {}

        def model_dump(self, exclude_none=True):
            return {"type": "tool_use", "id": self.id,
                    "name": self.name, "input": self.input}

    out = _serialize_content([_Blk("tool_use")])
    assert out == [{"type": "tool_use", "id": "tu_1", "name": "x", "input": {}}]


# ---------------------------------------------------------------------------
# THE SENTINEL'S SHAPE — the trap I nearly shipped
# ---------------------------------------------------------------------------

def test_the_sentinel_is_never_a_tool_use():
    """A tool_use-shaped sentinel flips ``finish`` to "tool_use" in every
    provider path, so the agent would try to EXECUTE a tool that does not
    exist. The sentinel must stay a text block."""
    d = _NovaBlock(text="").model_dump()
    assert d.get("type") == "text", (
        "an empty reply serialized as a tool_use — the cascade would run a "
        "phantom tool"
    )


def test_the_sentinel_serializes_non_empty():
    """...and it must be non-empty, or it is the very 400 Anthropic refuses."""
    d = _NovaBlock(text="").model_dump()
    assert isinstance(d.get("text"), str) and d["text"].strip()


def test_a_real_reply_is_untouched_by_the_sentinel():
    d = _NovaBlock(text="an answer").model_dump()
    assert d == {"type": "text", "text": "an answer"}
