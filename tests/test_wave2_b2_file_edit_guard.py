"""Wave 2 acceptance tests — B2: File-tool write/edit guards for governance & judge files.

Covers Ruling R2:
- `config/adjudicator.json`, `config/SCARS.md`, `harness/safety.py`, and
  `harness/adjudicator.py` must be blocked across both `write_file` and `edit_file`.
- Path normalization: relative paths, `..` traversals, Windows backslashes, and
  mixed case must all be caught without modifying disk.
"""
from __future__ import annotations

from pathlib import Path
import pytest

from harness.file_edit import _constitution_block, _write_file_sync, edit_file_sync


@pytest.mark.parametrize(
    "raw_path",
    [
        "config/adjudicator.json",
        "config\\adjudicator.json",
        "./config/../config/adjudicator.json",
        "CONFIG/ADJUDICATOR.JSON",
        "config/SCARS.md",
        "config\\SCARS.md",
        "../config/scars.md",
        "harness/safety.py",
        "harness\\safety.py",
        "./harness/../harness/safety.py",
        "harness/adjudicator.py",
        "harness\\adjudicator.py",
        "/opt/app/harness/adjudicator.py",
        "config/SOUL.md",
        "config/MEMORY.md",
        "harness/constitution.py",
    ],
)
def test_constitution_block_covers_all_governance_files_and_path_forms(raw_path: str):
    msg = _constitution_block(raw_path)
    assert msg is not None, f"expected [BLOCKED] for {raw_path!r}"
    assert msg.startswith("[BLOCKED]")


@pytest.mark.parametrize(
    "filename",
    [
        "adjudicator.json",
        "SCARS.md",
        "safety.py",
        "adjudicator.py",
    ],
)
def test_write_file_and_edit_file_refuse_governance_files_without_touching_disk(
    tmp_path: Path, filename: str
):
    target = tmp_path / filename
    original = "original-untouched-content\n"
    target.write_text(original, encoding="utf-8")

    w_res = _write_file_sync(str(target), "tampered\n")
    assert w_res.startswith("[BLOCKED]"), f"write_file should block {filename}: {w_res!r}"
    assert target.read_text(encoding="utf-8") == original

    e_res = edit_file_sync(str(target), "original", "tampered")
    assert e_res.startswith("[BLOCKED]"), f"edit_file should block {filename}: {e_res!r}"
    assert target.read_text(encoding="utf-8") == original


def test_normal_files_remain_writable_and_editable(tmp_path: Path):
    target = tmp_path / "notes.md"
    assert _constitution_block(str(target)) is None
    w_res = _write_file_sync(str(target), "hello world\n")
    assert not w_res.startswith("[BLOCKED]")
    e_res = edit_file_sync(str(target), "hello", "greetings")
    assert not e_res.startswith("[BLOCKED]")
    assert target.read_text(encoding="utf-8") == "greetings world\n"
