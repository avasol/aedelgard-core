"""Acceptance tests for I-058: edit_file sentinel refusal, post-turn compaction, and [error] ok=False."""
from __future__ import annotations

import asyncio
import inspect
from pathlib import Path

from harness import agent as agent_mod
from harness import file_edit, notarize


# ── 1. Sentinel refusal in edit_file and write_file ──────────────────────────

SENTINELS = [
    "[EDIT_FILE new_str -> /tmp/a.py (2048 chars, sha256:deadbeef) — use read_file]",
    "[EDIT_FILE old_str -> /tmp/a.py (2048 chars, sha256:deadbeef) — use read_file]",
    "[NOTARIZED -> notarized/general/doc.md | sha256: abcdef01 — canonical text sealed in vault; use read_file to inspect]",
    "[SCHEMATIC WRITTEN -> /tmp/diag.svg (4096 bytes) — canonical schematic on disk; use read_file to inspect]",
    "[SCHEMATIC -> /tmp/diag.svg]",
]


def test_edit_file_refuses_compaction_sentinels_without_mutating_disk(tmp_path: Path):
    target = tmp_path / "module.py"
    original = "def greet():\n    return 'hello'\n"
    target.write_text(original, encoding="utf-8")

    for sentinel in SENTINELS:
        res = file_edit.edit_file_sync(str(target), "return 'hello'", f"return {sentinel!r}")
        assert res.startswith("[error]"), f"expected [error] for {sentinel!r}, got {res!r}"
        assert target.read_text(encoding="utf-8") == original


def test_write_file_refuses_compaction_sentinels_without_writing(tmp_path: Path):
    target = tmp_path / "output.py"

    for sentinel in SENTINELS:
        res = asyncio.run(file_edit._write_file(str(target), f"DATA = {sentinel!r}\n"))
        assert res.startswith("[error]"), f"expected [error] for {sentinel!r}, got {res!r}"
        assert not target.exists()


def test_sentinel_refusal_exempts_notarize_file_edit_and_tests_paths(tmp_path: Path):
    sentinel = "[EDIT_FILE new_str -> /tmp/a.py (2048 chars, sha256:deadbeef) — use read_file]"

    exempt_files = [
        tmp_path / "notarize.py",
        tmp_path / "file_edit.py",
        tmp_path / "tests" / "test_sentinel_fixture.py",
    ]
    for p in exempt_files:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("MARKER = 'old'\n", encoding="utf-8")
        res = file_edit.edit_file_sync(str(p), "MARKER = 'old'", f"MARKER = {sentinel!r}")
        assert res.startswith("Edited "), f"expected exempt edit to succeed for {p}, got {res!r}"
        assert sentinel in p.read_text(encoding="utf-8")


# ── 2. Deferred mid-cascade & post-turn edit_file compaction ─────────────────

def test_compact_notarized_tool_use_defers_edit_file_when_requested():
    big_old = "a" * 700
    big_new = "b" * 700
    content = [{
        "type": "tool_use",
        "id": "tu_defer",
        "name": "edit_file",
        "input": {"path": "/tmp/big.py", "old_str": big_old, "new_str": big_new},
        "thought_signature": "keep-during-cascade",
    }]

    notarize.compact_notarized_tool_use(
        content,
        "tu_defer",
        "edit_file",
        "Edited /tmp/big.py: replaced 1 occurrence (700 -> 700 chars, 1 -> 1 lines)",
        True,
        defer_edit_file=True,
    )

    assert content[0]["input"]["old_str"] == big_old
    assert content[0]["input"]["new_str"] == big_new
    assert content[0]["thought_signature"] == "keep-during-cascade"


def test_compact_turn_edit_file_tool_uses_compacts_only_large_successful_edits():
    big_old = "x" * 700
    big_new = "y" * 700
    messages = [
        {"role": "user", "content": "please edit"},
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "tu_ok_big",
                    "name": "edit_file",
                    "input": {"path": "/tmp/ok.py", "old_str": big_old, "new_str": big_new},
                    "thought_signature": "sig-1",
                },
                {
                    "type": "tool_use",
                    "id": "tu_err_big",
                    "name": "edit_file",
                    "input": {"path": "/tmp/err.py", "old_str": big_old, "new_str": big_new},
                    "thought_signature": "sig-2",
                },
                {
                    "type": "tool_use",
                    "id": "tu_small",
                    "name": "edit_file",
                    "input": {"path": "/tmp/small.py", "old_str": "a = 1", "new_str": "a = 2"},
                    "thought_signature": "sig-3",
                },
            ],
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": "tu_ok_big",
                    "content": "Edited /tmp/ok.py: replaced 1 occurrence (700 -> 700 chars, 1 -> 1 lines)",
                },
                {
                    "type": "tool_result",
                    "tool_use_id": "tu_err_big",
                    "content": "[error] old_str not found in /tmp/err.py.",
                },
                {
                    "type": "tool_result",
                    "tool_use_id": "tu_small",
                    "content": "Edited /tmp/small.py: replaced 1 occurrence (5 -> 5 chars, 1 -> 1 lines)",
                },
            ],
        },
        {"role": "assistant", "content": [{"type": "text", "text": "Done."}]},
    ]

    compacted = notarize.compact_turn_edit_file_tool_uses(messages, start_idx=0)
    assert compacted == 1

    blocks = messages[1]["content"]
    assert blocks[0]["input"]["old_str"].startswith("[EDIT_FILE old_str -> /tmp/ok.py")
    assert blocks[0]["input"]["new_str"].startswith("[EDIT_FILE new_str -> /tmp/ok.py")
    assert "thought_signature" not in blocks[0]

    # Failed large edit stays intact
    assert blocks[1]["input"]["old_str"] == big_old
    assert blocks[1]["input"]["new_str"] == big_new
    assert blocks[1]["thought_signature"] == "sig-2"

    # Small successful edit stays intact
    assert blocks[2]["input"]["old_str"] == "a = 1"
    assert blocks[2]["input"]["new_str"] == "a = 2"
    assert blocks[2]["thought_signature"] == "sig-3"

    # Idempotent on second call
    assert notarize.compact_turn_edit_file_tool_uses(messages, start_idx=0) == 0


# ── 3. Agent wiring: [error] marks ok=False & edit_file deferred post-turn ───

def test_agent_loop_marks_lowercase_error_not_ok_and_defers_edit_file_compaction():
    src = inspect.getsource(agent_mod.GaladrielAgent._respond_inner)
    assert '"[error]"' in src or "'[error]'" in src
    assert "defer_edit_file=True" in src
    assert "compact_turn_edit_file_tool_uses" in src
