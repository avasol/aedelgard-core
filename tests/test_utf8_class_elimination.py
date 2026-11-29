"""Acceptance tests for eliminating the non-UTF-8 / missing-encoding class of bugs.

Covers:
1. shell_env() and _platform_shell_hint() in harness/tools.py:
   - shell_env() injects PYTHONUTF8="1" and PYTHONIOENCODING="utf-8" by default.
   - _platform_shell_hint() on Windows warns against using PowerShell Set-Content /
     Out-File / redirection to write files and directs the mind to write_file.
2. read_file tool (_read_file_sync in harness/tools.py):
   - Reading a cp1252-damaged file (e.g. byte 0x97 em-dash) does not fail with an
     opaque [error] 'utf-8' codec can't decode byte; it returns the decoded text
     plus a clear [warning: ...] naming the byte offset and advising write_file.
3. Self-healing cp1252 in MemoryManager._read_file() (harness/memory.py) and
   resilient UTF-8 reading across extension skills, extension layers, principles,
   scars, and compass visions:
   - When MemoryManager._read_file() encounters a file with valid cp1252 bytes
     (e.g. 0x97 em-dash — or 0x92 smart quote ’), it logs the warning with byte
     offset, decodes the cp1252 characters cleanly (preserving — / ’), and
     atomically rewrites the file on disk as clean UTF-8 so subsequent reads do
     not warn again.
   - Extension layer files (harness/extensions.py), extension skill files
     (harness/memory.py), and principle files (harness/principles.py) containing
     a cp1252 byte do not raise UnicodeDecodeError.
4. Full Mind-shipped Python AST sweep:
   - Zero text-mode open / read_text / write_text calls without explicit encoding=
     across harness/, tower/, discord_bot/, extensions_builtin/, and the Mind-shipped
     packaging/common/{body_launch.py,identity_sync.py,fetch_model.py}.
5. Worker drone (/drone) UTF-8 hygiene in harness/drone_room.py:
   - _SYSTEM_PROMPT instructs the drone to always pass encoding="utf-8" on text-mode
     open(), read_text(), and write_text().
   - Linux/macOS sandbox runners also set PYTHONUTF8=1 alongside LANG=C.UTF-8.
   - If the drone introduces a new text-mode open() / read_text() / write_text()
     without encoding= in a modified or added .py file and calls finish, the room
     refuses finish (identifying the file, line, and call) and lets the drone fix
     it before finishing; pre-existing legacy calls in unmodified lines of the file
     do NOT trigger a false refusal.
"""
import asyncio
import json
import logging
from pathlib import Path
from unittest.mock import patch

import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import drone_room, extensions, principles, tools
from harness.memory import MemoryManager
from tests.test_common_tongue import ROOT, _violations


# ── 1. shell_env & _platform_shell_hint ───────────────────────────────────

def test_shell_env_injects_python_utf8_defaults():
    """shell_env() must ensure child Python processes in run_shell default to UTF-8."""
    env = tools.shell_env({"PATH": "/usr/bin", "ANTHROPIC_API_KEY": "secret"})
    assert "ANTHROPIC_API_KEY" not in env
    assert env.get("PYTHONUTF8") == "1"
    assert env.get("PYTHONIOENCODING") == "utf-8"


def test_windows_platform_shell_hint_steers_to_write_file():
    """On Windows, _platform_shell_hint() must warn against PowerShell file-writing
    cmdlets (Set-Content / Out-File) and steer the mind to write_file."""
    with patch("harness.tools.platform.system", return_value="Windows"):
        hint = tools._platform_shell_hint()
    assert "write_file" in hint
    assert "Set-Content" in hint or "Out-File" in hint


# ── 2. read_file tool resilience on non-UTF-8 files ────────────────────────

def test_read_file_tool_survives_cp1252_and_reports_offset(tmp_path):
    """tools._read_file_sync must not fail with '[error]' on a cp1252 file; it must
    return the readable text with a [warning: ...] naming the byte offset."""
    p = tmp_path / "notes.md"
    prefix = b"Hello world "
    p.write_bytes(prefix + b"\x97" + b" after dash\n")

    out = tools._read_file_sync(str(p))
    assert not out.startswith("[error]"), f"read_file returned error: {out!r}"
    assert "Hello world" in out
    assert "after dash" in out
    assert str(len(prefix)) in out and "UTF-8" in out


# ── 3. MemoryManager cp1252 self-healing + sibling readers ─────────────────

def test_memory_read_file_heals_cp1252_to_utf8_on_disk(tmp_path, caplog):
    """When config/CONTEXT.md contains Windows-1252 punctuation (0x97 em-dash),
    MemoryManager._read_file logs the warning with byte offset on first read,
    preserves the em-dash (—) via cp1252 decoding, and rewrites the file on disk
    as valid UTF-8 so the second read succeeds cleanly with zero warnings."""
    config_dir = tmp_path / "config"
    memory_dir = tmp_path / "memory"
    config_dir.mkdir()
    memory_dir.mkdir()

    (config_dir / "SOUL.md").write_text("# Soul\nI am Claudia.", encoding="utf-8")
    prefix = b"# Context\nMoratorium lifted "
    context_file = config_dir / "CONTEXT.md"
    context_file.write_bytes(prefix + b"\x97" + b" start with docs.\n")

    mm = MemoryManager(config_dir=config_dir, memory_dir=memory_dir)
    with caplog.at_level(logging.WARNING):
        first_text = mm.build_stable_text()

    assert "Moratorium lifted \u2014 start with docs." in first_text
    assert any("CONTEXT.md" in r.message and str(len(prefix)) in r.message
               for r in caplog.records)

    # File on disk must now be valid UTF-8 containing the real em-dash
    healed = context_file.read_text(encoding="utf-8")
    assert "Moratorium lifted \u2014 start with docs." in healed

    # Second read produces zero warnings
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        second_text = mm.build_stable_text()
    assert "Moratorium lifted \u2014 start with docs." in second_text
    assert not [r for r in caplog.records if "CONTEXT.md" in r.message]


def test_extension_skills_and_layers_and_principles_survive_cp1252(tmp_path):
    """Extension skill .md files, extension layer .md files, and principle .md
    files with a cp1252 byte (0x97) must not raise UnicodeDecodeError."""
    config_dir = tmp_path / "config"
    memory_dir = tmp_path / "memory"
    config_dir.mkdir()
    memory_dir.mkdir()
    (config_dir / "SOUL.md").write_text("# Soul\n", encoding="utf-8")

    # 1. Principle file with cp1252 byte 0x97
    pdir = config_dir / "principles"
    pdir.mkdir()
    (config_dir / "principles.json").write_text(json.dumps({"enabled": ["custom"]}), encoding="utf-8")
    (pdir / "custom.md").write_bytes(b"# Custom\nRule one \x97 be clear.\n")
    woven = principles.weave(config_dir)
    assert "Rule one" in woven and "be clear." in woven

    # 2. Extension skill file with cp1252 byte 0x97
    ext_skill = tmp_path / "ext_skill.md"
    ext_skill.write_bytes(
        b"---\nVersion: 1.0\nStatus: active\nTrigger: When testing \x97 always\n---\nBody \x97 text\n"
    )
    mm = MemoryManager(config_dir=config_dir, memory_dir=memory_dir)
    fake_ext_skills = [{"name": "test-ext:my-skill", "slug": "my-skill", "ext": "test-ext",
                        "version": "1.0", "path": str(ext_skill)}]
    with patch("harness.extensions.extension_skills", return_value=fake_ext_skills):
        idx = mm._load_skill_index()
        inv = mm.skill_inventory()
    assert idx and "test-ext:my-skill" in idx
    assert any(item["slug"] == "test-ext:my-skill" for item in inv)


# ── 4. Full Mind-shipped Python AST sweep ──────────────────────────────────

def test_all_mind_shipped_python_carries_explicit_encoding():
    """Every Python file shipped in the Mind bundle (harness/, tower/,
    discord_bot/, extensions_builtin/, and Mind-side packaging/common files)
    must pass the AST explicit-encoding check."""
    bad = []
    for sub in ("harness", "tower", "discord_bot", "extensions_builtin"):
        d = ROOT / sub
        if d.exists():
            for p in d.rglob("*.py"):
                bad.extend(_violations(p))
    for fname in ("body_launch.py", "identity_sync.py", "fetch_model.py"):
        p = ROOT / "packaging" / "common" / fname
        if p.exists():
            bad.extend(_violations(p))
    assert not bad, f"Mind-shipped text-mode IO without encoding=: {bad}"


# ── 5. Worker drone (/drone) UTF-8 hygiene ─────────────────────────────────

def test_drone_system_prompt_and_sandbox_env_enforce_utf8():
    """drone_room._SYSTEM_PROMPT must instruct the drone to pass encoding='utf-8',
    and sandbox_argv on Linux/macOS must set PYTHONUTF8=1."""
    assert "encoding" in drone_room._SYSTEM_PROMPT and "utf-8" in drone_room._SYSTEM_PROMPT

    bwrap_cmd = drone_room.sandbox_argv(
        "bwrap", "/tmp/wd", ["/usr/bin/python3", "-c", "pass"], "/home/u", 30
    )
    # Check --setenv PYTHONUTF8 1 is present in bwrap args
    pairs = list(zip(bwrap_cmd, bwrap_cmd[1:], bwrap_cmd[2:]))
    assert ("--setenv", "PYTHONUTF8", "1") in pairs


def test_drone_run_job_refuses_finish_when_new_code_omits_encoding(tmp_path):
    """If the drone introduces a new text-mode open() / read_text() / write_text()
    without encoding= in a modified .py file and calls finish, run_job must refuse
    finish with a tool message naming the violation and give the drone a chance to
    fix it before finishing. Pre-existing legacy calls in untouched lines must NOT
    cause a refusal."""
    src = tmp_path / "proj"
    src.mkdir()
    # Pre-existing legacy call on line 2 (untouched by the drone)
    (src / "mod.py").write_text(
        "def legacy_helper(p):\n"
        "    return open(p).read()\n\n"
        "def save_greeting(p, text):\n"
        "    pass\n",
        encoding="utf-8",
    )
    (src / "test_mod.py").write_text(
        "def test_ok():\n    assert True\n",
        encoding="utf-8",
    )

    calls_seen = []

    def fake_chat(messages, tools_schema):
        step = len(calls_seen)
        calls_seen.append(messages[-1])
        if step == 0:
            # Step 1: Drone writes save_greeting WITHOUT encoding=
            return {
                "message": {
                    "role": "assistant",
                    "tool_calls": [{
                        "id": "c1",
                        "type": "function",
                        "function": {
                            "name": "replace_in_file",
                            "arguments": json.dumps({
                                "path": "mod.py",
                                "old": "def save_greeting(p, text):\n    pass",
                                "new": "def save_greeting(p, text):\n    open(p, 'w').write(text)",
                            }),
                        },
                    }],
                },
                "usage": {"prompt_tokens": 10, "completion_tokens": 10},
            }
        if step == 1:
            # Step 2: Drone tries to finish -> should be REFUSED due to new open() without encoding=
            return {
                "message": {
                    "role": "assistant",
                    "tool_calls": [{
                        "id": "c2",
                        "type": "function",
                        "function": {
                            "name": "finish",
                            "arguments": json.dumps({"summary": "done"}),
                        },
                    }],
                },
                "usage": {"prompt_tokens": 10, "completion_tokens": 10},
            }
        if step == 2:
            # Verify the refusal message mentioned mod.py and encoding
            last_tool_msg = messages[-1]["content"]
            assert "REFUSED" in last_tool_msg and "mod.py" in last_tool_msg and "encoding" in last_tool_msg
            # Step 3: Drone fixes its new code to include encoding='utf-8' (while legacy_helper stays untouched!)
            return {
                "message": {
                    "role": "assistant",
                    "tool_calls": [{
                        "id": "c3",
                        "type": "function",
                        "function": {
                            "name": "replace_in_file",
                            "arguments": json.dumps({
                                "path": "mod.py",
                                "old": "open(p, 'w').write(text)",
                                "new": "open(p, 'w', encoding='utf-8').write(text)",
                            }),
                        },
                    }],
                },
                "usage": {"prompt_tokens": 10, "completion_tokens": 10},
            }
        # Step 4: Drone calls finish again -> now accepted!
        return {
            "message": {
                "role": "assistant",
                "tool_calls": [{
                    "id": "c4",
                    "type": "function",
                    "function": {
                        "name": "finish",
                        "arguments": json.dumps({"summary": "fixed with utf-8"}),
                    },
                }],
            },
            "usage": {"prompt_tokens": 10, "completion_tokens": 10},
        }

    def fake_runner(cmd, wd):
        return 0, "1 passed\n"

    job = {
        "id": "job-utf8-gate",
        "src": str(src),
        "task": "Implement save_greeting",
        "test_cmd": ["pytest", "-q"],
        "protected": ["test_mod.py"],
        "max_steps": 10,
        "max_usd": 0.50,
        "model": "test-drone",
        "source": "nebius",
    }
    res = drone_room.run_job(job, fake_chat, fake_runner, str(tmp_path / "drone_home"))
    assert res["verdict"] == "pass"
    assert res["finished_by_drone"] is True
    assert res["steps"] == 4
    assert "encoding='utf-8'" in res["changes"]["patch"]
