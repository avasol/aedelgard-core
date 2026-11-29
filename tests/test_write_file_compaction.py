"""Any large, successful write_file is compacted to an on-disk pointer after the turn.

The schematic case (I-060) already did this for .svg / *schematic*.html /
*diagram*.html. A written file of any other kind is just as canonical on disk,
so its `content` need not be re-sent with every later request: after the turn
it becomes ``[FILE WRITTEN -> <path> (<N> bytes, sha256:<8>) — ...]`` and the
model uses read_file to see the text again.

Like edit_file (I-058) it always waits for the end of the turn, so a model
mid-cascade never sees the pointer and cannot imitate it as file content.
"""
from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

from harness import file_edit, notarize

BIG = "def handler():\n    return 1\n" * 100            # well over the threshold
OK = f"Written {len(BIG)} bytes to src/app.py"
POINTER = ("[FILE WRITTEN -> src/app.py (2048 bytes, sha256:deadbeef) — "
           "canonical content on disk; use read_file to inspect]")


def _turn(content=BIG, result=OK, path="src/app.py"):
    return [
        {"role": "user", "content": "write it"},
        {"role": "assistant", "content": [
            {"type": "tool_use", "id": "tu-1", "name": "write_file",
             "input": {"path": path, "content": content},
             "thought_signature": "gem_sig"},
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "tu-1", "content": result},
        ]},
    ]


def _block(messages):
    return messages[1]["content"][0]


# ── end-of-turn compaction ───────────────────────────────────────────────────

def test_large_successful_write_file_becomes_a_pointer_after_the_turn():
    messages = _turn()
    assert notarize.compact_turn_edit_file_tool_uses(messages) == 1
    block = _block(messages)
    pointer = block["input"]["content"]
    digest = hashlib.sha256(BIG.encode("utf-8")).hexdigest()[:8]
    assert pointer.startswith("[FILE WRITTEN -> src/app.py ")
    assert f"({len(BIG.encode('utf-8'))} bytes, sha256:{digest})" in pointer
    assert "read_file" in pointer
    assert len(pointer) < 200
    assert block["input"]["path"] == "src/app.py"
    assert "thought_signature" not in block
    # idempotent: nothing left to compact
    assert notarize.compact_turn_edit_file_tool_uses(messages) == 0
    assert block["input"]["content"] == pointer


def test_small_write_file_stays_verbatim():
    small = "x = 1\n"
    messages = _turn(content=small, result="Written 6 bytes to src/app.py")
    assert notarize.compact_turn_edit_file_tool_uses(messages) == 0
    assert _block(messages)["input"]["content"] == small
    assert _block(messages)["thought_signature"] == "gem_sig"


def test_write_file_that_did_not_report_a_write_keeps_its_text():
    """Only the tool's own success line proves the text is on disk."""
    for result in (
        "[BLOCKED] constitution file",
        "[error] disk full",
        "Error: tool timed out",
        "Refused: this repo belongs to another heading",
        "",
    ):
        messages = _turn(result=result)
        assert notarize.compact_turn_edit_file_tool_uses(messages) == 0, result
        assert _block(messages)["input"]["content"] == BIG


def test_write_file_without_a_result_keeps_its_text():
    messages = _turn()[:2]
    assert notarize.compact_turn_edit_file_tool_uses(messages) == 0
    assert _block(messages)["input"]["content"] == BIG


def test_schematic_write_file_keeps_its_own_pointer():
    messages = _turn(path="docs/flow.svg", result="Written 2800 bytes to docs/flow.svg")
    assert notarize.compact_turn_edit_file_tool_uses(messages) == 1
    assert _block(messages)["input"]["content"].startswith("[SCHEMATIC WRITTEN -> docs/flow.svg ")


# ── mid-cascade: always deferred ─────────────────────────────────────────────

def test_write_file_is_never_compacted_mid_cascade():
    messages = _turn()
    assistant_content = messages[1]["content"]          # a single-call message
    notarize.compact_notarized_tool_use(
        assistant_content, "tu-1", "write_file", OK, True, defer_edit_file=True)
    assert _block(messages)["input"]["content"] == BIG
    assert _block(messages)["thought_signature"] == "gem_sig"


def test_write_file_compacts_at_the_tip_when_not_deferring():
    messages = _turn()
    notarize.compact_notarized_tool_use(
        messages[1]["content"], "tu-1", "write_file", OK, True)
    assert _block(messages)["input"]["content"].startswith("[FILE WRITTEN -> src/app.py ")
    assert "thought_signature" not in _block(messages)


# ── the new pointer is a sentinel like the others ────────────────────────────

def test_file_written_pointer_is_refused_as_file_content(tmp_path: Path):
    target = tmp_path / "out.py"
    res = asyncio.run(file_edit._write_file(str(target), f"DATA = {POINTER!r}\n"))
    assert res.startswith("[error]")
    assert not target.exists()

    target.write_text("DATA = 'old'\n", encoding="utf-8")
    res = file_edit.edit_file_sync(str(target), "'old'", repr(POINTER))
    assert res.startswith("[error]")
    assert target.read_text(encoding="utf-8") == "DATA = 'old'\n"


def test_file_written_pointer_is_not_a_notarizable_body():
    assert notarize.compaction_sentinel_in(POINTER) == "[FILE WRITTEN ->"
    assert notarize.compaction_sentinel_in(f"Some prose.\n\n{POINTER}\n") == "[FILE WRITTEN ->"
    assert notarize.compaction_sentinel_in(f"Quoted: `{POINTER}`") == ""
