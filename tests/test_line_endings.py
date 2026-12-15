"""CRLF line endings: named when a shell shows them, kept when a drone edits.

A file saved on Windows ends its lines with CRLF. On Linux that breaks scripts,
patches and diffs, each in its own words, so the wound never looked the same
twice. ``harness.line_endings.hint`` names it in one voice on run_shell output;
the drone room keeps a file's endings when it edits and reports an
endings-only change instead of a whole-file diff.
"""
from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys

import pytest

from harness import drone_room, line_endings, tools

NOTE = "[line endings]"
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell symptoms")


# ── naming the wound ─────────────────────────────────────────────────────

@pytest.mark.parametrize("output", [
    "./x.sh: line 2: $'\\r': command not found",
    "./x.sh: line 5: syntax error near unexpected token `$'\\r''",
    "bash: ./x.sh: /bin/bash\r: bad interpreter: No such file or directory",
    "bash: ./x.sh: /bin/bash^M: bad interpreter: No such file or directory",
    "/usr/bin/env: 'bash\\r': No such file or directory",
    "diff --git a/f b/f\n--- a/f\n+++ b/f\n@@ -1,2 +1,2 @@\n-one\r\n-two\r\n+one\n+two\n",
])
def test_symptoms_are_named(output):
    note = line_endings.hint(output)
    assert NOTE in note and "CRLF" in note and "renormalize" in note


@pytest.mark.parametrize("output", [
    "",
    "ok",
    "bash: foo: command not found",
    "error: patch failed: missing.txt:3\nerror: missing.txt: patch does not apply",
    "diff --git a/f b/f\n--- a/f\n+++ b/f\n@@ -1 +1 @@\n-one\r\n+uno\n",
    None,
])
def test_other_output_gets_no_note(output):
    assert line_endings.hint(output) == ""


def test_patch_failure_is_named_only_when_the_file_has_crlf(tmp_path):
    (tmp_path / "w.txt").write_bytes(b"a\r\nb\r\n")
    (tmp_path / "u.txt").write_bytes(b"a\nb\n")
    out = "error: patch failed: {0}:1\nerror: {0}: patch does not apply"
    assert "w.txt, which has CRLF" in line_endings.hint(out.format("w.txt"), tmp_path)
    assert line_endings.hint(out.format("u.txt"), tmp_path) == ""
    hunk = "patching file w.txt\nHunk #1 FAILED at 1.\n1 out of 1 hunk FAILED"
    assert "w.txt" in line_endings.hint(hunk, tmp_path)


# ── the real tools, end to end ───────────────────────────────────────────

@posix_only
@pytest.mark.skipif(not shutil.which("bash"), reason="needs bash")
def test_run_shell_names_a_crlf_script(tmp_path):
    (tmp_path / "x.sh").write_bytes(b"#!/bin/sh\r\necho hi\r\ncd .\r\n")
    out = asyncio.run(tools._run_shell("bash x.sh", str(tmp_path)))
    assert NOTE in out


@posix_only
def test_run_shell_stays_quiet_on_an_lf_script(tmp_path):
    (tmp_path / "x.sh").write_bytes(b"echo hi\n")
    assert asyncio.run(tools._run_shell("sh x.sh", str(tmp_path))) == "hi"


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
def test_git_apply_failure_on_a_crlf_file_is_named(tmp_path):
    (tmp_path / "f.txt").write_bytes(b"one\r\ntwo\r\n")
    (tmp_path / "p.diff").write_bytes(b"--- a/f.txt\n+++ b/f.txt\n@@ -1,2 +1,2 @@\n one\n-two\n+2\n")
    run = subprocess.run(["git", "apply", "p.diff"], cwd=tmp_path, capture_output=True, text=True)
    assert run.returncode != 0
    assert "f.txt, which has CRLF" in line_endings.hint(run.stderr, tmp_path)


# ── the drone room keeps a file's endings ────────────────────────────────

class _Room:
    """Just enough of a drone room to call its file tools on a directory."""

    def __init__(self, wd):
        self.wd = str(wd)

    def _is_protected(self, rel):
        return False

    def _resolve(self, path, must_exist=False):
        return str(self.wd + "/" + path)


def test_replace_in_a_crlf_file_keeps_crlf(tmp_path):
    (tmp_path / "f.txt").write_bytes(b"one\r\ntwo\r\nthree\r\n")
    drone_room.Room.replace_in_file(_Room(tmp_path), "f.txt", "one\ntwo\n", "one\n2\n")
    assert (tmp_path / "f.txt").read_bytes() == b"one\r\n2\r\nthree\r\n"


def test_write_over_a_crlf_file_keeps_crlf_and_a_new_file_gets_lf(tmp_path):
    (tmp_path / "f.txt").write_bytes(b"one\r\n")
    room = _Room(tmp_path)
    drone_room.Room.write_file(room, "f.txt", "uno\ndos\n")
    drone_room.Room.write_file(room, "g.txt", "new\n")
    assert (tmp_path / "f.txt").read_bytes() == b"uno\r\ndos\r\n"
    assert (tmp_path / "g.txt").read_bytes() == b"new\n"


def test_changes_reports_endings_only_and_a_patch_that_applies(tmp_path):
    src, wd = tmp_path / "src", tmp_path / "wd"
    src.mkdir()
    wd.mkdir()
    (src / "eol.txt").write_bytes(b"a\r\nb\r\n")
    (wd / "eol.txt").write_bytes(b"a\nb\n")
    (src / "f.txt").write_bytes(b"one\r\ntwo\r\n")
    (wd / "f.txt").write_bytes(b"one\r\n2\r\n")
    ch = drone_room.changes(src, wd)
    assert ch["eol_only"] == ["eol.txt"]
    assert "eol.txt" not in ch["patch"]
    if shutil.which("git"):
        (tmp_path / "p.diff").write_text(ch["patch"], encoding="utf-8", newline="")
        subprocess.run(["git", "apply", "--directory=src", "p.diff"], cwd=tmp_path, check=True)
        assert (src / "f.txt").read_bytes() == b"one\r\n2\r\n"
