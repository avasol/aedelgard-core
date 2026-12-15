"""THE CARRIAGE RETURN — name a CRLF line-ending failure when a shell shows one.

A file saved on Windows ends its lines with CRLF (``\\r\\n``); Linux tools want
LF. The ``\\r`` is invisible in an editor, and each tool fails in its own words:
bash says ``$'\\r': command not found``, a shebang says ``bad interpreter``,
``git apply`` says ``patch does not apply``, a diff shows every line changed.
Each looks like a one-off, so the same wound is never seen twice and never
scars. This module reads a shell's output for those symptoms and returns one
note that names the cause and the fix, always in the same words, so the mind
can see the repeat and file it.

It also keeps the count per machine: ``record()`` appends one row —
``{"at": ..., "source": ..., "kind": ..., "count": ...}`` — to
``<data root>/line_endings.jsonl`` (beside ``wakings.jsonl``, never in
``config/``, so it does not travel with the mind). A path and a file's contents
never enter that file: only the source, the kind and a count. ``GET
/api/vitals`` reports the 30-day rollup as ``line_endings_30d``
(tower/status_routes.py).

Code only names the wound. It never edits a file, never writes a scar and never
raises: promotion stays the mind's call (constitution: The Scar Doctrine).
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

log = logging.getLogger("aedelgard.line_endings")

__all__ = ["NAME", "default_data_root", "hint", "record", "summary"]

NAME = "line_endings.jsonl"

# bash: `x.sh: line 2: $'\r': command not found`, `syntax error near unexpected token `$'\r''`
_BASH_CR = re.compile(r"\$'\\r'")
# A shebang with a CR on it: `/bin/bash^M: bad interpreter`, `/usr/bin/env: 'bash\r': No such file`
_SHEBANG_CR = re.compile(r"(?:\r|\^M|\\r)['’]?: (?:bad interpreter|No such file or directory)")
# git apply: `error: patch failed: a.txt:3`, `error: a.txt: patch does not apply`
_GIT_APPLY = re.compile(r"(?m)^error: (?:patch failed: (?P<a>.+?):\d+|(?P<b>.+?): patch does not apply)\s*$")
# patch(1): `patching file a.txt` … `Hunk #1 FAILED at 3.`
_PATCH_FILE = re.compile(r"(?m)^patching file [`']?(?P<f>.+?)[`']?\s*$")

_MAX_FILES = 5
_MAX_READ = 1_000_000

_NOTE = (
    "\n[line endings] {what}. Cause: Windows CRLF line endings (\\r\\n) where LF is "
    "expected; the \\r is invisible in an editor. Fix: convert to LF "
    "(`sed -i 's/\\r$//' FILE`), or in a git repo put `* text=auto eol=lf` in "
    ".gitattributes and run `git add --renormalize .`. If this wound is not new, "
    "file it as a correction so it can scar."
)


def default_data_root():
    """The per-machine data folder from body env vars, or ``None`` outside a body.

    Checks ``AEDELGARD_DATA_DIR``, then the parent of ``AEDELGARD_DOTENV`` or
    ``AEDELGARD_CONFIG_DIR``. Returning ``None`` when unset prevents unit tests
    from polluting a host's live ``line_endings.jsonl``.
    """
    env = os.environ.get("AEDELGARD_DATA_DIR", "")
    if isinstance(env, str) and env.strip():
        return Path(env.strip()).expanduser()
    for var in ("AEDELGARD_DOTENV", "AEDELGARD_CONFIG_DIR"):
        val = os.environ.get(var, "")
        if isinstance(val, str) and val.strip():
            return Path(val.strip()).expanduser().parent
    return None


def record(data_root, source, kind, count=1, now=None) -> None:
    """Append one metric row. Never raises; stores no path and no content."""
    try:
        n = int(count)
    except (TypeError, ValueError):
        return
    if data_root is None or n <= 0:
        return
    try:
        at = (now or datetime.now()).isoformat(timespec="seconds")
        row = {"at": at, "source": str(source), "kind": str(kind), "count": n}
        with open(Path(data_root) / NAME, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
    except Exception:
        log.warning("line_endings: could not record this event", exc_info=True)


def _empty(window: int) -> dict:
    return {"window_days": window, "shell_failures": 0, "drone_preserved": 0,
            "drone_eol_only": 0, "by_kind": {}}


def summary(data_root, days: int = 30, now=None) -> dict:
    """The last ``days`` days of CRLF metrics. Read only: never creates the file.

    A line that cannot be read is skipped, and a row whose date will not parse
    is ignored. Never raises.
    """
    try:
        window = int(days)
    except (TypeError, ValueError):
        window = 30
    out = _empty(window)
    if data_root is None:
        return out
    try:
        text = (Path(data_root) / NAME).read_text(encoding="utf-8")
    except Exception:
        return out
    cutoff = (now or datetime.now()) - timedelta(days=window)
    for line in text.splitlines():
        try:
            row = json.loads(line)
            at = datetime.fromisoformat(row["at"])
            count = int(row["count"])
            if count <= 0 or at < cutoff:
                continue
            source = row.get("source")
            kind = str(row.get("kind") or "")
        except Exception:
            continue
        if source == "shell":
            out["shell_failures"] += count
        elif source == "drone_preserve":
            out["drone_preserved"] += count
        elif source == "drone_eol_only":
            out["drone_eol_only"] += count
        if kind:
            out["by_kind"][kind] = out["by_kind"].get(kind, 0) + count
    return out


def _has_crlf(name: str, cwd) -> bool:
    path = Path(name.strip())
    if not path.is_absolute() and cwd:
        path = Path(cwd) / path
    try:
        with open(path, "rb") as fh:
            return b"\r\n" in fh.read(_MAX_READ)
    except (OSError, ValueError):
        return False


def _patched_files(output: str) -> list[str]:
    names = [m.group("a") or m.group("b") for m in _GIT_APPLY.finditer(output)]
    if "FAILED" in output:
        names += [m.group("f") for m in _PATCH_FILE.finditer(output)]
    return list(dict.fromkeys(n for n in names if n))[:_MAX_FILES]


def _eol_only_diff(output: str) -> bool:
    """A diff whose removed and added lines are the same text but for a CR."""
    minus, plus = [], []
    for line in output.split("\n"):
        if line.startswith("-") and not line.startswith("---"):
            minus.append(line[1:])
        elif line.startswith("+") and not line.startswith("+++"):
            plus.append(line[1:])
    if not minus or len(minus) != len(plus):
        return False
    if not any(s.endswith("\r") for s in minus + plus):
        return False
    return [s.rstrip("\r") for s in minus] == [s.rstrip("\r") for s in plus]


def hint(output, cwd=None, data_root=None) -> str:
    """A one-paragraph note when ``output`` shows a CRLF failure, else ``""``.

    A real symptom is counted once, per machine, under ``source="shell"``.
    """
    if not isinstance(output, str) or not output:
        return ""
    try:
        if _BASH_CR.search(output):
            kind = "bash_cr"
            what = "The shell choked on a carriage return (`$'\\r'`)"
        elif _SHEBANG_CR.search(output):
            kind = "shebang_cr"
            what = "A script's first line ends in a carriage return, so its interpreter was not found"
        elif crlf := [f for f in _patched_files(output) if _has_crlf(f, cwd)]:
            kind = "patch_crlf"
            what = "The patch did not apply to " + ", ".join(crlf) + ", which has CRLF line endings"
        elif _eol_only_diff(output):
            kind = "eol_only_diff"
            what = "This diff changes line endings only, not text"
        else:
            return ""
    except Exception:
        return ""
    record(default_data_root() if data_root is None else data_root, "shell", kind)
    return _NOTE.format(what=what)
