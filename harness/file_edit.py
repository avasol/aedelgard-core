"""First-class `edit_file(path, old_str, new_str)` tool & shared file-write helpers.

Implements docs/SPEC_edit_file_and_fast_gate.md §1:
- Exact unique-match UTF-8 replacement preserving CRLF/LF byte-for-byte.
- Atomic write via temporary file in the same directory + os.replace().
- Full security & governance parity with `write_file`: Constitution write guard,
  tracked-skill threat scan + patch recording, identity checkpoint sync, and
  commands/ red-tier approval prompt formatting.
"""
from __future__ import annotations

import asyncio
import logging
import os
import tempfile
from pathlib import Path

log = logging.getLogger("aedelgard.file_edit")

EDIT_FILE_TOOL_SCHEMA = {
    "name": "edit_file",
    "description": (
        "Surgically edit a UTF-8 file by replacing one exact unique occurrence "
        "of old_str with new_str. Preserves line endings byte-for-byte via an "
        "atomic write. Fails without modifying disk if old_str is empty, "
        "identical to new_str, missing, or matches more than once."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Absolute or relative path to the file.",
            },
            "old_str": {
                "type": "string",
                "description": "Exact existing text to replace (must occur once).",
            },
            "new_str": {
                "type": "string",
                "description": "Replacement text.",
            },
        },
        "required": ["path", "old_str", "new_str"],
    },
}


#: Governance files that must never be written or edited by the file tools
#: without explicit human approval. Both the canonical CONSTITUTION_FILENAMES
#: set (constitution/soul/memory) and the adjudicator/safety/SCARS files are
#: covered. Matching is on the normalized basename, case-insensitively.
_PROTECTED_GOVERNANCE_BASENAMES: frozenset[str] = frozenset(
    {
        "adjudicator.json",
        "SCARS.md",
        "safety.py",
        "adjudicator.py",
        "constitution.py",
        "SOUL.md",
        "MEMORY.md",
        # Rung 3 (SPEC_sanctified_recipes.md §1): the sanctified-recipes trust
        # store and its module are ring 0 — a recipe may never sanctify itself.
        "sanctified_recipes.json",
        "sanctified.py",
    }
)


def _normalized_basename(path: str) -> str:
    """Normalize separators/`..` and return the lowercased final path component."""
    try:
        normalized = os.path.normpath(path.replace("\\", "/"))
    except Exception:
        normalized = path.replace("\\", "/")
    normalized = normalized.replace("\\", "/")
    return normalized.rsplit("/", 1)[-1].lower()


def _constitution_block(path: str) -> str | None:
    """Return a [BLOCKED] message if `path` targets a constitutional file."""
    from .safety import CONSTITUTION_FILENAMES, CONSTITUTION_WRITE_WARNING

    if not isinstance(path, str) or not path.strip():
        return None
    protected = {name.lower() for name in CONSTITUTION_FILENAMES}
    protected |= {name.lower() for name in _PROTECTED_GOVERNANCE_BASENAMES}
    if _normalized_basename(path.strip()) in protected:
        return (
            "[BLOCKED] " + CONSTITUTION_WRITE_WARNING + "\n\n"
            f"Attempted path: `{path}`\n"
            "To proceed, ask the user for explicit confirmation, then "
            "use run_shell with a red-tier-approved command instead."
        )
    return None


COMPACTION_SENTINEL_MARKERS = (
    "[EDIT_FILE new_str ->",
    "[EDIT_FILE old_str ->",
    "[NOTARIZED ->",
    "[SCHEMATIC WRITTEN ->",
    "[SCHEMATIC ->",
    "[FILE WRITTEN ->",
)

#: Tools/paths that legitimately store sentinel text (fixtures, docs, the
#: compaction implementation itself) are exempt from sentinel refusal.
_COMPACTION_SENTINEL_EXEMPT_BASENAMES = frozenset({"notarize.py", "file_edit.py"})


def _check_compaction_sentinel(path: str, text: str) -> str | None:
    """Return an ``[error]`` message if `text` contains a compaction sentinel.

    Compaction rewrites large `edit_file`/`write_file` payloads into pointers
    such as ``[EDIT_FILE new_str -> /tmp/a.py (2048 chars, ...) — use read_file]``.
    Models occasionally imitate those markers as *literal file content*, which
    would corrupt the target file. Refuse such payloads before touching disk.

    Files that must be able to contain the markers (the notarize/compaction
    implementation itself and test fixtures) are exempt.
    """
    if not isinstance(text, str) or not text:
        return None
    try:
        p = Path(path).expanduser()
    except Exception:
        return None
    if p.name in _COMPACTION_SENTINEL_EXEMPT_BASENAMES or "tests" in p.parts:
        return None
    for marker in COMPACTION_SENTINEL_MARKERS:
        if marker in text:
            return (
                f"[error] Refused to write compaction sentinel {marker!r} into {path}. "
                "That marker is a compaction pointer emitted by the harness, not "
                "file content. Re-read the file and supply the full literal text."
            )
    return None


def _maybe_sync_identity(path: str) -> None:
    """If `path` is one of the body's identity files, run a checkpoint sync.
    Silent + best-effort: any failure (not an aedk body, no network, import
    missing on a non-body harness) is swallowed."""
    try:
        name = Path(path).name
        if name not in ("SOUL.md", "MEMORY.md", "CONTEXT.md"):
            return
        data_dir = os.environ.get("AEDELGARD_DATA_DIR") or os.environ.get("AEDELGARD_CONFIG_DIR")
        if not data_dir:
            return
        dd = Path(data_dir)
        if dd.name == "config":
            dd = dd.parent
        from packaging.common.identity_sync import sync_identity_checkpoint

        sync_identity_checkpoint(dd, reason=f"write:{name}")
    except Exception:
        pass


def _write_file_sync(path: str, content: str) -> str:
    """Synchronous file write, run in executor."""
    blocked = _constitution_block(path)
    if blocked:
        return blocked

    sentinel_refusal = _check_compaction_sentinel(path, content)
    if sentinel_refusal:
        return sentinel_refusal

    p = Path(path).expanduser()
    from . import skill_usage as _su

    is_skill = _su.is_tracked_skill_file(p) or (
        p.parent.name == "skills" and p.suffix.lower() == ".md"
    )
    if is_skill:
        from .threat_scan import first_threat_message as _first_threat

        threat_msg = _first_threat(content, scope="context")
        if threat_msg:
            return f"[BLOCKED] Skill write refused: {threat_msg}"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8", newline="\n")
    if _su.is_tracked_skill_file(p):
        try:
            _su.record_skill_patch(p.parent, p.stem)
        except Exception:
            pass
    return f"Written {len(content)} bytes to {path}"


async def _write_file(path: str, content: str) -> str:
    """Write content to a file without blocking the event loop."""
    blocked = _constitution_block(path)
    if blocked:
        return blocked
    loop = asyncio.get_running_loop()
    try:
        result = await loop.run_in_executor(None, _write_file_sync, path, content)
    except Exception as e:
        return f"[error] {e}"
    await loop.run_in_executor(None, _maybe_sync_identity, path)
    return result


def _atomic_write_utf8(p: Path, text: str) -> None:
    """Write exact UTF-8 bytes atomically via a sibling temp file + os.replace."""
    fd, tmp_name = tempfile.mkstemp(dir=p.parent, prefix=f".{p.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(text.encode("utf-8"))
        os.replace(tmp_name, p)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def edit_file_sync(path: str, old_str: str, new_str: str) -> str:
    """Synchronous exact-match UTF-8 file edit, run in executor."""
    if not isinstance(path, str) or not path.strip():
        return "[error] path must be a non-empty string."
    if not isinstance(old_str, str) or old_str == "":
        return "[error] old_str must be a non-empty string."
    if not isinstance(new_str, str):
        return "[error] new_str must be a string."
    if old_str == new_str:
        return "[error] old_str and new_str are identical (no-op edit rejected)."

    sentinel_refusal = _check_compaction_sentinel(path, new_str)
    if sentinel_refusal:
        return sentinel_refusal

    blocked = _constitution_block(path)
    if blocked:
        return blocked

    p = Path(path).expanduser()
    if not p.exists():
        return f"[error] File not found: {path}"
    if p.is_dir():
        return f"[error] Path is a directory, not a file: {path}"

    try:
        text = p.read_bytes().decode("utf-8")
    except UnicodeDecodeError as e:
        return f"[error] File is not valid UTF-8 ({path}: byte {e.start})."

    count = text.count(old_str)
    if count == 0:
        norm_text = text.replace("\r\n", "\n")
        norm_old = old_str.replace("\r\n", "\n")
        if norm_old and norm_text.count(norm_old) > 0:
            return (
                f"[error] old_str not found in {path} "
                "(hint: line ending mismatch — file contains CRLF/LF differences)."
            )
        return f"[error] old_str not found in {path}."
    if count > 1:
        return (
            f"[error] old_str matched {count} times in {path}; "
            "provide more surrounding context so the match is unique."
        )

    updated = text.replace(old_str, new_str, 1)

    from . import skill_usage as _su

    is_skill = _su.is_tracked_skill_file(p) or (
        p.parent.name == "skills" and p.suffix.lower() == ".md"
    )
    if is_skill:
        from .threat_scan import first_threat_message as _first_threat

        threat_msg = _first_threat(updated, scope="context")
        if threat_msg:
            return f"[BLOCKED] Skill edit refused: {threat_msg}"

    _atomic_write_utf8(p, updated)

    if _su.is_tracked_skill_file(p):
        try:
            _su.record_skill_patch(p.parent, p.stem)
        except Exception:
            pass

    old_lines = len(old_str.splitlines())
    new_lines = len(new_str.splitlines())
    return (
        f"Edited {path}: replaced 1 occurrence "
        f"({len(old_str)} -> {len(new_str)} chars, {old_lines} -> {new_lines} lines)"
    )


async def edit_file(path: str, old_str: str, new_str: str) -> str:
    """Async edit_file tool entry point."""
    loop = asyncio.get_running_loop()
    try:
        result = await loop.run_in_executor(None, edit_file_sync, path, old_str, new_str)
    except Exception as e:
        return f"[error] {e}"
    if result.startswith("Edited "):
        await loop.run_in_executor(None, _maybe_sync_identity, path)
    return result


def format_command_approval_text(tool_name: str, tool_input: dict) -> str:
    """Format the red-tier operator approval prompt for commands/ mutations."""
    path = (tool_input or {}).get("path", "")
    if tool_name == "edit_file":
        old_str = (tool_input or {}).get("old_str", "")
        new_str = (tool_input or {}).get("new_str", "")
        return (
            f"Edit inside commands/ (a recipe is future code): {path}\n\n"
            f"--- old_str ---\n{old_str}\n\n+++ new_str +++\n{new_str}"
        )
    content = (tool_input or {}).get("content", "")
    return f"Write into commands/ (a recipe is future code): {path}\n\n{content}"


async def dispatch_file_tool(name: str, inputs: dict) -> str:
    """Dispatch write_file or edit_file from harness.tools._execute_tool_inner."""
    if name == "edit_file":
        return await edit_file(inputs["path"], inputs["old_str"], inputs["new_str"])
    return await _write_file(inputs["path"], inputs["content"])
