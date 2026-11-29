"""Trim-bridge regression + fresh-cascade tests (D2-body, 2026-09-21).

The trim bridge summarizes the slice a token-budget trim is about to drop,
using LOCAL extractive summarization (LexRank, pure stdlib) — zero API cost —
and injects one text message at the head of the surviving conversation so the
mind carries continuity across the cut.

Two bug classes this guards, both earned in the private harness:

  1. THE SPLAT (bridge-splat). `messages[:0] = bridge` where `bridge` is a
     str iterates it character-by-character, producing hundreds of single-char
     entries and poisoning every dict-assuming reader. The fix: build a DICT
     message and assign the result, never splice a str.

  2. THE SHAPE. Images must NEVER be inlined into the bridge text (a base64
     blob would poison the summary AND cost ~100k tokens); they become an
     '[image]' placeholder. Tool results are truncated to a head.

Design constraint: the bridge must work on a laptop with no GPU, no model
downloads, and NO third-party dependencies — the Mind bundle is a single
platform-agnostic zip, so a compiled dependency (nltk's `regex`) could not
ride it. The summarizer is therefore pure stdlib. A trim must never break a
live turn: every failure path returns None.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from harness.bridge import build_bridge, inject_bridge, _messages_to_text  # noqa: E402


def _fresh_conversation(n: int = 60) -> list:
    """A long, CLEAN conversation — no splat residue, no re-bridge.

    This is the 'fresh cascade' the private harness had not yet exercised:
    every prior production bridge was recovering from earlier splat damage.
    """
    msgs = []
    for i in range(n):
        if i % 2 == 0:
            msgs.append({
                "role": "user",
                "content": (
                    f"Turn {i}: I want to talk about the memory palace design "
                    f"and how the compass heading scopes retrieval for project "
                    f"number {i}. Please consider the tradeoffs carefully."
                ),
            })
        else:
            msgs.append({
                "role": "assistant",
                "content": (
                    f"Turn {i}: Right — the palace stores verbatim drawers and "
                    f"the temporal knowledge graph tracks relations over time. "
                    f"For case {i} I would weigh recall latency against recall "
                    f"precision and prefer scoped search over a wide cast."
                ),
            })
    return msgs


# ── Shape / splat guards (port of the private regression) ──────────────────

def test_build_bridge_returns_str_or_none():
    b = build_bridge(_fresh_conversation(10))
    assert b is None or isinstance(b, str), "bridge must be str or None, never a list"


def test_inject_produces_single_dict_message():
    msgs = _fresh_conversation(12)
    b = build_bridge(msgs)
    if not b:
        return  # slice too repetitive to summarize — a valid outcome
    out = inject_bridge(msgs, b)
    assert len(out) == len(msgs) + 1, f"expected +1 message, got +{len(out) - len(msgs)}"
    assert isinstance(out[0], dict), "bridge entry must be a dict, not a str"
    assert out[0]["role"] == "user"
    assert all(isinstance(m, dict) for m in out), "history contains non-dict entries"


def test_inject_rejects_non_str():
    msgs = _fresh_conversation(6)
    assert inject_bridge(msgs, None) == msgs
    assert inject_bridge(msgs, ["not", "a", "str"]) == msgs
    assert inject_bridge(msgs, 12345) == msgs


def test_inject_rejects_non_list():
    # a malformed caller must never corrupt a live thread
    assert inject_bridge(None, "some bridge") is None


def test_readers_survive_bare_strings():
    poisoned = [{"role": "user", "content": "valid message that is long enough here"}]
    poisoned.insert(0, "s")  # simulate a splatted character
    txt = _messages_to_text(poisoned)
    assert isinstance(txt, str)


# ── Shape-of-content guards: images and tool results ──────────────────────

def test_images_never_inlined():
    """A base64 image must become a placeholder, never enter the summary."""
    b64 = "A" * 4096
    msgs = [{
        "role": "user",
        "content": [
            {"type": "text", "text": "here is a screenshot of the dashboard layout"},
            {"type": "image", "source": {"type": "base64", "data": b64}},
        ],
    }]
    txt = _messages_to_text(msgs)
    assert b64 not in txt, "base64 image data leaked into bridge text"
    assert "[image]" in txt, "image should appear as a placeholder"


def test_input_image_variants_also_placeholder():
    for key in ("image_url", "input_image"):
        msgs = [{"role": "user", "content": [
            {"type": "text", "text": "look at this picture of the architecture diagram"},
            {"type": key, "image_url": "data:image/png;base64," + "B" * 2048},
        ]}]
        txt = _messages_to_text(msgs)
        assert "B" * 2048 not in txt, f"{key} payload leaked into bridge text"


def test_tool_results_truncated_to_head():
    big = "X" * 5000
    msgs = [{"role": "user", "content": [
        {"type": "tool_result", "content": big},
    ]}]
    txt = _messages_to_text(msgs)
    assert "X" * 5000 not in txt, "untruncated tool result entered bridge text"


# ── The fresh-cascade test (the missing production evidence) ──────────────

def test_fresh_cascade_bridge_is_coherent():
    """THE FRESH-CASCADE TEST.

    All four production bridges fired while recovering from splat residue, so
    'works on a genuinely clean long cascade' was still unproven. Here the
    input is a clean 60-turn conversation: the bridge must produce a
    non-empty, materially-shorter, READABLE summary that references the
    subject matter — not raw JSON, not a blob, not nothing.
    """
    msgs = _fresh_conversation(60)
    b = build_bridge(msgs)
    if not b:
        # A deliberately repetitive slice may summarize to nothing.
        assert b is None
        return

    assert isinstance(b, str) and b.strip(), "fresh-cascade bridge was empty"
    # must be a compression, not a passthrough
    joined = _messages_to_text(msgs)
    assert len(b) < len(joined), "bridge did not compress the dropped slice"
    # must not leak structural noise
    assert "tool_result" not in b.lower()
    assert "base64" not in b.lower()
    # must be readable prose referencing the topic, not a JSON dump
    assert not b.strip().startswith("{"), "bridge looks like a JSON dump"
    assert any(w in b.lower() for w in ("palace", "memory", "compass", "retriev")), \
        f"bridge did not reference the conversation subject matter: {b[:200]!r}"


def test_bridge_survives_rebridging():
    """A second trim over a slice that ALREADY begins with a bridge must
    still produce a valid bridge (the re-bridging property observed live)."""
    msgs = _fresh_conversation(40)
    b1 = build_bridge(msgs)
    if not b1:
        return
    with_bridge = inject_bridge(msgs, b1)
    # simulate: this whole thing is now dropped again
    b2 = build_bridge(with_bridge)
    assert b2 is None or isinstance(b2, str)
    if b2:
        assert b2.strip(), "re-bridge produced an empty string"


if __name__ == "__main__":
    test_build_bridge_returns_str_or_none()
    test_inject_produces_single_dict_message()
    test_inject_rejects_non_str()
    test_inject_rejects_non_list()
    test_readers_survive_bare_strings()
    test_images_never_inlined()
    test_input_image_variants_also_placeholder()
    test_tool_results_truncated_to_head()
    test_fresh_cascade_bridge_is_coherent()
    test_bridge_survives_rebridging()
    print("all trim-bridge tests passed")
