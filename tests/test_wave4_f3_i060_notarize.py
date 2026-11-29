"""Wave 4 F3 + I-060 acceptance tests: notarize seal_verdict fail-closed, sentinel refusal, deferred compaction."""
from __future__ import annotations

from pathlib import Path
import pytest

from harness import notarize


def test_seal_verdict_fails_closed_when_registered_seal_missing(tmp_path: Path):
    res = notarize.notarize_document(
        tmp_path,
        title="Fail Closed Canon",
        heading="general",
        kind="spec",
        body="Canonical text that must stay registered.\n",
    )
    assert res["document"]["verified"] is True

    # Delete the detached seal registry: seal_verdict MUST fail closed (verified=False)
    reg = notarize.seal_registry_path(tmp_path)
    reg.unlink()

    fetched = notarize.get_notarized_document(tmp_path, "general", "fail-closed-canon")
    assert fetched is not None
    assert fetched["verified"] is False


def test_seal_verdict_direct_missing_registered_seal_returns_false():
    body = "Some verified text.\n"
    sha = notarize.body_seal(body)
    doc = {"meta": {"sha256": sha}, "body": body, "registered_seal": ""}
    assert notarize.seal_verdict(doc) is False


def test_notarize_document_refuses_compaction_sentinel_bodies(tmp_path: Path):
    sentinels = [
        "[NOTARIZED -> notarized/general/doc.md | sha256: abcdef01 — canonical text sealed in vault; use read_file to inspect]",
        "[SCHEMATIC WRITTEN -> /tmp/diag.svg (4096 bytes) — canonical schematic on disk; use read_file to inspect]",
        "[EDIT_FILE new_str -> /tmp/a.py (2048 chars, sha256:deadbeef) — use read_file]",
    ]
    for sentinel in sentinels:
        with pytest.raises(ValueError, match="(?i)sentinel|compaction|pointer"):
            notarize.notarize_document(
                tmp_path,
                title="Corrupted Plan",
                heading="general",
                kind="spec",
                body=sentinel,
            )
    assert not (tmp_path / "notarized" / "general" / "corrupted-plan.md").exists()


def test_seal_verdict_flags_sentinel_stub_body_as_unverified():
    stub = "[NOTARIZED -> notarized/general/doc.md | sha256: deadbeef — canonical text sealed in vault; use read_file to inspect]"
    sha = notarize.body_seal(stub)
    doc = {"meta": {"sha256": sha}, "body": stub, "registered_seal": sha}
    assert notarize.seal_verdict(doc) is False


def test_compact_notarized_tool_use_defers_notarize_and_schematic_mid_cascade():
    body_text = "# Canonical Mission Plan\n\nFull detailed body.\n"
    svg_text = "<svg><text>Diagram</text></svg>"
    assistant_content = [
        {
            "type": "tool_use",
            "id": "tu-notarize",
            "name": "notarize",
            "input": {"title": "Plan", "body": body_text},
            "thought_signature": "sig-n",
        },
        {
            "type": "tool_use",
            "id": "tu-svg",
            "name": "write_file",
            "input": {"path": "docs/schematics/flow.svg", "content": svg_text},
            "thought_signature": "sig-s",
        },
    ]
    notarize_result = (
        "Notarized `Plan` -> notarized/general/plan.md\n"
        "sha256: 0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    )
    notarize.compact_notarized_tool_use(
        assistant_content, "tu-notarize", "notarize", notarize_result, True, defer_edit_file=True
    )
    notarize.compact_notarized_tool_use(
        assistant_content, "tu-svg", "write_file", "Wrote docs/schematics/flow.svg", True, defer_edit_file=True
    )

    # Mid-cascade: neither body nor schematic content should be replaced by a sentinel yet
    assert assistant_content[0]["input"]["body"] == body_text
    assert assistant_content[1]["input"]["content"] == svg_text

    # End-of-turn: compact_turn_edit_file_tool_uses compacts both deferred calls cleanly
    messages = [
        {"role": "user", "content": "Notarize the plan"},
        {"role": "assistant", "content": assistant_content},
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "tu-notarize", "content": notarize_result},
                {"type": "tool_result", "tool_use_id": "tu-svg", "content": "Wrote docs/schematics/flow.svg"},
            ],
        },
        {"role": "assistant", "content": [{"type": "text", "text": "Sealed."}]},
    ]
    compacted = notarize.compact_turn_edit_file_tool_uses(messages, start_idx=0)
    assert compacted == 2
    assert assistant_content[0]["input"]["body"].startswith("[NOTARIZED -> ")
    assert assistant_content[1]["input"]["content"].startswith("[SCHEMATIC WRITTEN -> ")
    assert "thought_signature" not in assistant_content[0]
    assert "thought_signature" not in assistant_content[1]
