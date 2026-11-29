"""THE COMMON TONGUE (v0.19.2) — a Unicode mind must never die on an ASCII pipe.

Field wound (2026-07-12, the first family user): `'ascii' codec can't encode
character '\\u25b8' in position 42` killed an entire turn on a fresh Windows
body. These tests guard the class, not the frame:

1. harden_stdio() makes an ASCII-encoded stdio survive any glyph.
2. The approval prompt (the one dynamic print) survives a hostile stderr.
3. AST sweep: EVERY text-mode file IO in harness/ and tower/ carries an
   explicit encoding= (multi-line-call-proof — grep lied twice today).
4. The boot path wires the guards.
"""

import ast
import io
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

ROOT = Path(__file__).resolve().parent.parent


# ── 1. the hardened stdio survives what killed her turn ──────────────────

def test_hardened_ascii_stdio_survives_the_triangle():
    code = (
        "import sys; sys.path.insert(0, sys.argv[1])\n"
        "from harness.stdio_guard import harden_stdio\n"
        "harden_stdio()\n"
        "print('x' * 42 + '\\u25b8')\n"          # her exact wound
        "print('\\U0001f9dd\\u200d\\u2640\\ufe0f \\u25b8 \\u2694')\n"
    )
    r = subprocess.run(
        [sys.executable, "-c", code, str(ROOT)],
        capture_output=True,
        env={"PYTHONIOENCODING": "ascii", "SYSTEMROOT": "C:\\Windows",
             "PATH": "/usr/bin:/bin"},
    )
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")


def test_unhardened_ascii_stdio_reproduces_the_wound():
    """The control: without the guard, the exact field error occurs."""
    r = subprocess.run(
        [sys.executable, "-c", "print('x' * 42 + '\\u25b8')"],
        capture_output=True,
        env={"PYTHONIOENCODING": "ascii", "SYSTEMROOT": "C:\\Windows",
             "PATH": "/usr/bin:/bin"},
    )
    assert r.returncode != 0
    assert b"'ascii' codec can't encode" in r.stderr
    assert b"position 42" in r.stderr


# ── 2. the approval prompt never kills the turn ──────────────────────────

class _AsciiStderr(io.TextIOWrapper):
    pass


def test_approval_prompt_survives_hostile_stderr(monkeypatch):
    from harness import local_approval

    hostile = io.TextIOWrapper(io.BytesIO(), encoding="ascii", errors="strict")
    monkeypatch.setattr(sys, "stderr", hostile)
    # Must not raise, whatever the stream does with it.
    local_approval._default_output("the mind wants to run: echo '\u25b8 hello'")
    hostile.flush()
    assert b"\\u25b8" in hostile.buffer.getvalue()


# ── 3. AST sweep: no text-mode file IO without explicit encoding ─────────

def _violations(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = None
        if isinstance(node.func, ast.Attribute):
            name = node.func.attr
        elif isinstance(node.func, ast.Name):
            name = node.func.id
        if name in ("read_text", "write_text"):
            if not any(k.arg == "encoding" for k in node.keywords):
                out.append((path.name, node.lineno, name))
        elif name == "open":
            # tarfile.open / zipfile / os.open lookalikes: only guard builtin
            # open (Name node) — attribute opens handle their own modes.
            if not isinstance(node.func, ast.Name):
                continue
            mode = ""
            if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                mode = str(node.args[1].value)
            for k in node.keywords:
                if k.arg == "mode" and isinstance(k.value, ast.Constant):
                    mode = str(k.value.value)
            if "b" in mode:
                continue
            if not any(k.arg == "encoding" for k in node.keywords):
                out.append((path.name, node.lineno, "open"))
    return out


def test_all_text_io_carries_explicit_encoding():
    bad = []
    for sub in ("harness", "tower"):
        for p in (ROOT / sub).rglob("*.py"):
            bad.extend(_violations(p))
    assert not bad, f"text-mode IO without encoding=: {bad}"


# ── 4. boot wires the guards ──────────────────────────────────────────────

def test_boot_calls_the_guards():
    main = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "harden_stdio()" in main
    assert "attach_file_log(" in main
    guard = (ROOT / "harness" / "stdio_guard.py").read_text(encoding="utf-8")
    assert 'errors="replace"' in guard


def test_file_log_attaches_and_writes_unicode(tmp_path):
    import logging
    from harness.stdio_guard import attach_file_log

    root = logging.getLogger()
    before = list(root.handlers)
    try:
        attach_file_log(tmp_path)
        logging.getLogger("tongue-test").warning("glyph: \u25b8")
        for h in root.handlers:
            h.flush()
        logf = tmp_path / "logs" / "body.log"
        assert logf.exists()
        assert "\u25b8" in logf.read_text(encoding="utf-8")
    finally:
        for h in list(root.handlers):
            if h not in before:
                root.removeHandler(h)
                h.close()
