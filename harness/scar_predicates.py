"""scar_predicates.py — E1 MACHINE-ENFORCED SCAR PREDICATES.

A prose scar says "before you commit, check X". This module makes that gate
EXECUTABLE: a scar may ship a deterministic, local check command, and the
harness runs it whenever the shell command about to run matches the scar's
trigger. No network, no model, no judgement — just an exit code.

Contract (see ``<data_root>/config/scar_predicates.json``)::

    {"predicates": [
        {"scar_id": "S004",
         "name": "no private names in public repos",
         "command_regex": "\\bgit\\s+(commit|push)\\b",   # trigger
         "path_contains": ["public-repo"],               # optional scope
         "check_cmd": ["{python}", "-c", "..."],         # exit 0 == pass
         "timeout_s": 5.0,                               # clamped 0.5..60
         "on_error": "allow",                            # timeout/OSError policy
         "pass_command": false,                          # true: command on stdin
         "enabled": true}
    ]}

Design rules
  * FAIL OPEN on anything we cannot understand: a missing/corrupt config, a
    bad regex, a broken predicate row — all skipped, never raised. A guard
    that can kill the body it guards is worse than no guard.
  * FAIL CLOSED on what we DO understand: a check that exits non-zero returns
    a ``PredicateResult(passed=False)`` whose reason names the scar.
  * ``on_error`` decides the ambiguous cases (timeout, exec failure):
    ``allow`` (default) skips the predicate; ``deny`` blocks with
    ``returncode=None`` — an unverifiable gate is not a passed gate.
  * Every reason goes through ``harness.redact.redact_text``: a check whose
    stderr quotes a key must never echo that key back into the conversation.
  * ``shell=True`` is never used; the command list is executed verbatim, with
    ``{python}`` and ``{harness}`` (this package's folder) filled in. On a
    packaged body ``{python}`` runs through the Shell (``check_runner.py``),
    and a check that never started is never read as a pass.
  * A check sees the command only if it asks (``pass_command: true``), on stdin:
    an environment variable has a size limit, and a check that cannot start is
    skipped, so a long command would have passed unseen.
"""

from __future__ import annotations

import inspect
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

__all__ = ["PredicateResult", "load_predicates", "evaluate", "check_file_write"]

CONFIG_RELPATH = Path("config") / "scar_predicates.json"
SCARS_RELPATH = Path("config") / "SCARS.md"
OPT_OUT_ENV = "AEDELGARD_SCAR_PREDICATES"
_log = logging.getLogger(__name__)

MIN_TIMEOUT_S = 0.5
MAX_TIMEOUT_S = 60.0
DEFAULT_TIMEOUT_S = 10.0

_REASON_EXCERPT = 300

# `git -C <dir>` (also `git --git-dir=…` style flags before it) — the repo the
# command actually targets, which need not be the current working directory.
_GIT_C_RE = re.compile(
    r"\bgit\b(?:\s+-{1,2}[^\s;&|]+)*\s+-C\s*(?:=\s*)?(?P<dir>\"[^\"]*\"|'[^']*'|[^\s;&|]+)"
)

# Leading or chained `cd <dir>` (including Windows `cd /d <dir>`) — captures
# directory changes inside a shell pipeline before `git commit`/`git push`.
_CD_RE = re.compile(
    r"(?:^|[;&|(\n])\s*cd(?:\s+/d)?\s+(?P<dir>\"[^\"]+\"|'[^']+'|[^\s;&|()]+)",
    re.IGNORECASE,
)

# The global repo-locating options, as they appear inside a command line. They
# are stripped before regex matching so that a trigger written for the natural
# shape (`git push …`) still fires on `git -C /repo push …`.
_GIT_LOCATOR_RE = re.compile(
    r"\s+(?:-C\s*(?:=\s*)?(?:\"[^\"]*\"|'[^']*'|[^\s;&|]+)"
    r"|--(?:git-dir|work-tree)(?:\s*=\s*|\s+)(?:\"[^\"]*\"|'[^']*'|[^\s;&|]+))"
)

try:  # THE VEIL — never echo a secret out of a check's output.
    from .redact import redact_text as _redact_text
except Exception:  # pragma: no cover - redact is a sibling module
    _redact_text = None  # type: ignore[assignment]


@dataclass(slots=True)
class PredicateResult:
    """Outcome of one scar predicate. ``passed`` is False only for a verdict."""

    scar_id: str
    name: str
    passed: bool
    reason: str
    returncode: Optional[int] = None
    elapsed_ms: int = 0


# ── config ───────────────────────────────────────────────────────────


def load_predicates(data_root: Path | str) -> list[dict]:
    """Predicate rows from ``<data_root>/config/scar_predicates.json``.

    Returns ``[]`` — never raises — when the file is missing, unreadable,
    undecodable, not JSON, or not shaped like a predicate list.
    """
    try:
        raw = (Path(data_root) / CONFIG_RELPATH).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError, TypeError, ValueError):
        return []
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return []

    rows: Any = data.get("predicates") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


# ── helpers ──────────────────────────────────────────────────────────


def _redact(text: str) -> str:
    """Veil `text`. If redaction itself fails, drop the text (fail closed)."""
    if not text:
        return ""
    try:
        if _redact_text is None:
            return "<REDACTED:unavailable>"
        clean, _hits = _redact_text(text)
        return clean if isinstance(clean, str) else "<REDACTED:unavailable>"
    except Exception:
        return "<REDACTED:unavailable>"


def _as_text(value: Any) -> str:
    try:
        return value if isinstance(value, str) else ("" if value is None else str(value))
    except Exception:
        return ""


def _regex_matches(pattern: Any, command: str) -> bool:
    """True when `pattern` matches `command`. An invalid regex matches nothing."""
    if not isinstance(pattern, str) or not pattern:
        return False
    try:
        return re.search(pattern, command) is not None
    except (re.error, TypeError, ValueError, OverflowError):
        return False


def _git_c_dirs(command: str) -> list[str]:
    dirs: list[str] = []
    try:
        for match in _GIT_C_RE.finditer(command):
            raw = (match.group("dir") or "").strip().strip("'\"")
            if raw:
                dirs.append(raw)
    except (re.error, TypeError, ValueError):
        return []
    return dirs


def _cd_dirs(command: str, working_dir: Path | str | None = None) -> list[str]:
    """Effective directories entered via `cd <dir>` in *command*, most-recent first.

    Relative targets are resolved against the preceding `cd` directory or
    *working_dir* so `cd ../public-repo && git commit` points at the real path.
    """
    dirs: list[str] = []
    base_text = _as_text(working_dir).strip()
    base: Path | None = Path(base_text).expanduser() if base_text else None
    try:
        for match in _CD_RE.finditer(command):
            raw = (match.group("dir") or "").strip().strip("'\"")
            if not raw or raw == "-":
                continue
            p = Path(raw).expanduser()
            if not p.is_absolute() and base is not None:
                p = (base / p).resolve(strict=False)
            resolved = str(p)
            dirs.append(resolved)
            base = p
    except (re.error, TypeError, ValueError, OSError):
        return []
    dirs.reverse()
    return dirs


def _command_variants(command: str) -> list[str]:
    """The command as typed, plus the same command with the global
    repo-locator options removed. A trigger regex is tried against each, so
    `\\bgit\\s+(commit|push)\\b` matches `git -C /repo push origin main`."""
    variants = [command]
    try:
        stripped = _GIT_LOCATOR_RE.sub(" ", command)
        stripped = " ".join(stripped.split())
        if stripped and stripped != command:
            variants.append(stripped)
    except (re.error, TypeError, ValueError):
        pass
    return variants


def _path_scope_matches(filters: Any, command: str, working_dir: Path | str | None) -> bool:
    """`path_contains` is satisfied by the explicit target repo (`git -C` or
    `cd`), else `working_dir`, else (only when neither is known) the raw
    command text. An absent/empty filter list scopes nothing."""
    if filters is None:
        return True
    if isinstance(filters, str):
        filters = [filters]
    if not isinstance(filters, (list, tuple)):
        return True
    needles = [_as_text(n).strip().lower() for n in filters]
    needles = [n for n in needles if n]
    if not needles:
        return True

    explicit_targets = _git_c_dirs(command) + _cd_dirs(command, working_dir)
    wd_text = _as_text(working_dir).strip()
    if explicit_targets:
        haystacks = explicit_targets
    elif wd_text:
        haystacks = [wd_text]
    else:
        haystacks = [command] if command else []
    for needle in needles:
        for hay in haystacks:
            if needle in hay.lower():
                return True
    return False


SHELL_TOOLS = frozenset({"run_shell", "shell", "bash"})
DEFAULT_TOOL = "run_shell"


def _tool_name(value: Any) -> str:
    """The tool a call names, normalised. Empty means the shell tool."""
    return _as_text(value).strip().lower() or DEFAULT_TOOL


def _row_tools(row: dict) -> list[str]:
    """The tools a predicate row gates. Absent/garbled means shell only."""
    value = row.get("tools")
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return [DEFAULT_TOOL]
    names = [t for t in (_as_text(v).strip().lower() for v in value) if t]
    return names or [DEFAULT_TOOL]


def _row_applies_to_tool(row: dict, tool: str) -> bool:
    """True when this row opted into *tool*. A row without ``tools`` gates only
    the shell: a command predicate must never fire on a file write."""
    return _tool_name(tool) in _row_tools(row)


def _file_scope_matches(row: dict, file_path: Any) -> bool:
    """``file_path_regex`` and ``path_contains`` scoped against the target path.

    An absent/empty filter scopes nothing; a present-but-unusable regex matches
    nothing (fail open: the row is simply skipped)."""
    hay = _as_text(file_path)
    pattern = row.get("file_path_regex")
    if isinstance(pattern, str) and pattern:
        if not _regex_matches(pattern, hay):
            return False

    filters = row.get("path_contains")
    if filters is None:
        return True
    if isinstance(filters, str):
        filters = [filters]
    if not isinstance(filters, (list, tuple)):
        return True
    needles = [n for n in (_as_text(v).strip().lower() for v in filters) if n]
    if not needles:
        return True
    if not hay:
        return False
    lowered = hay.lower()
    return any(needle in lowered for needle in needles)


def _file_target_dir(file_path: Any, working_dir: Path | str | None,
                     data_root: Path | str | None) -> str | None:
    """cwd for a file-content check: the target file's parent when it already
    exists, else `working_dir`, else `data_root` — taking the first existing."""
    candidates: list[str] = []
    text = _as_text(file_path).strip()
    if text:
        try:
            candidates.append(str(Path(text).expanduser().parent))
        except (OSError, ValueError):
            pass
    for extra in (working_dir, data_root):
        extra_text = _as_text(extra).strip()
        if extra_text:
            candidates.append(extra_text)
    for candidate in candidates:
        try:
            if Path(candidate).expanduser().is_dir():
                return candidate
        except (OSError, ValueError):
            continue
    return None


def _stdin_payload(row: dict, command: str, content: Any) -> Optional[str]:
    """What the check should read on stdin, or None when it reads nothing.

    ``pass_content: true`` feeds the new file content; ``pass_command: true``
    feeds the command (and the content too, when there is content to inspect,
    which is what a file write carries instead of a command line)."""
    wants_content = row.get("pass_content") is True
    wants_command = row.get("pass_command") is True
    if content is not None and (wants_content or wants_command):
        return _as_text(content)
    if wants_content:
        return ""  # the check asked: give it a deterministic empty stdin
    if wants_command:
        return command
    return None


def _clamp_timeout(value: Any) -> float:
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_S
    if seconds != seconds or seconds <= 0:  # NaN or nonsense
        return DEFAULT_TIMEOUT_S
    return max(MIN_TIMEOUT_S, min(MAX_TIMEOUT_S, seconds))


def _on_error(row: dict) -> str:
    verdict = _as_text(row.get("on_error")).strip().lower()
    return verdict if verdict in {"allow", "deny"} else "allow"


_SCAR_ID_RE = re.compile(r"^\s*[-*]\s*\[((?:S|R)\d{3})")


def _scar_id_key(value: Any) -> str:
    """A predicate row's ``scar_id`` in the shape SCARS.md writes it."""
    return _as_text(value).strip().upper()


def _active_scar_ids(data_root: Path | str | None) -> Optional[set[str]]:
    """Scar ids listed inside the BEGIN..END block of ``<data_root>/config/SCARS.md``.

    None means 'no ledger, gate nothing' -- an isolated predicate config (or an
    unreadable ledger) must keep working exactly as before. A ledger that is
    present but whose block is empty returns an empty set: every scar retired.
    """
    try:
        text = (Path(data_root) / SCARS_RELPATH).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError, TypeError, ValueError):
        return None

    try:
        from .scars import BEGIN, END
    except Exception:  # pragma: no cover - scars is a sibling module
        BEGIN, END = "<!-- scars:begin -->", "<!-- scars:end -->"
    if BEGIN not in text or END not in text:
        return None  # not a scar ledger we can read: no gating
    body = text.split(BEGIN, 1)[1].split(END, 1)[0]

    active: set[str] = set()
    for line in body.splitlines():
        match = _SCAR_ID_RE.match(line)
        if match:
            active.add(match.group(1).upper())
    return active


def _build_check_cmd(value: Any) -> list[str]:
    """`check_cmd` as an argv list, with ``{python}`` expanded to this
    interpreter and ``{harness}`` to this package's folder. A row with no
    usable command yields ``[]`` (skipped)."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)) or not value:
        return []
    harness_dir = str(Path(__file__).resolve().parent)
    argv: list[str] = []
    for part in value:
        if not isinstance(part, str):
            return []
        argv.append(
            part.replace("{python}", sys.executable).replace("{harness}", harness_dir)
        )
    if not argv or not argv[0]:
        return []
    return argv


def _frozen_launch(argv: list[str]) -> tuple[list[str], Optional[dict], Optional[str]]:
    """How to start `argv`: unchanged, except a ``{python}`` check on a
    packaged body. There ``sys.executable`` is the body, not Python, so the
    check goes through the Shell's ``--run-mcp`` script mode and
    ``check_runner.py``, with a proof file the runner deletes when it starts.
    Returns ``(argv, env, proof_path)``; raises OSError when this Shell cannot
    run Python (then ``on_error`` decides, as for any check that cannot start).
    """
    if not getattr(sys, "frozen", False) or argv[0] != sys.executable:
        return argv, None, None
    if os.environ.get("AEDELGARD_SHELL_RUN_MCP") != "1":
        raise OSError("this Shell cannot run Python checks; update the app")
    here = Path(__file__).resolve().parent
    fd, proof = tempfile.mkstemp(prefix="scar-check-", suffix=".proof")
    os.close(fd)
    env = {**os.environ,
           "AEDELGARD_CHECK_ARGV": json.dumps(argv[1:]),
           "AEDELGARD_CHECK_PROOF": proof}
    return ([sys.executable, "--run-mcp", str(here.parent), str(here / "check_runner.py")],
            env, proof)


def _never_ran(proof: Optional[str]) -> bool:
    """True when the runner left its proof file in place (it never started).
    Removes the file either way."""
    if not proof:
        return False
    try:
        os.unlink(proof)
    except FileNotFoundError:
        return False
    except OSError:
        pass
    return True


def _target_dir(command: str, working_dir: Path | str | None,
                data_root: Path | str | None) -> str | None:
    """cwd for the check: the `git -C` target, else effective `cd` target,
    else `working_dir`, else `data_root` — taking the first existing dir."""
    cd_dirs = _cd_dirs(command, working_dir)
    base_for_git_c = cd_dirs[0] if cd_dirs else _as_text(working_dir).strip()
    git_dirs: list[str] = []
    for raw in _git_c_dirs(command):
        p = Path(raw).expanduser()
        if not p.is_absolute() and base_for_git_c:
            p = (Path(base_for_git_c).expanduser() / p).resolve(strict=False)
        git_dirs.append(str(p))

    candidates: list[str] = git_dirs + cd_dirs
    for extra in (working_dir, data_root):
        text = _as_text(extra).strip()
        if text:
            candidates.append(text)
    for candidate in candidates:
        try:
            if Path(candidate).expanduser().is_dir():
                return candidate
        except (OSError, ValueError):
            continue
    return None


def _excerpt(text: Any, limit: int = _REASON_EXCERPT) -> str:
    try:
        body = _as_text(text).strip()
    except Exception:
        return ""
    if not body:
        return ""
    first = next((line.strip() for line in body.splitlines() if line.strip()), "")
    first = " ".join(first.split())
    if len(first) > limit:
        first = first[: limit - 1].rstrip() + "…"
    return first


def _elapsed_ms(started: float) -> int:
    try:
        return max(0, int(round((time.monotonic() - started) * 1000)))
    except Exception:
        return 0


def _label(scar_id: str, name: str) -> str:
    if name:
        return f"[{scar_id}] {name}"
    return f"[{scar_id}]"


# ── execution ────────────────────────────────────────────────────────


def _run_check(row: dict, argv: list[str], command: str,
               working_dir: Path | str | None,
               data_root: Path | str | None,
               file_path: Any = None,
               content: Any = None,
               file_mode: bool = False) -> Optional[PredicateResult]:
    """Run one predicate's check. None means 'no objection'."""
    scar_id = _as_text(row.get("scar_id")).strip() or "?"
    name = _as_text(row.get("name")).strip()
    label = _label(scar_id, name)
    timeout = _clamp_timeout(row.get("timeout_s", DEFAULT_TIMEOUT_S))
    if file_mode:
        cwd = _file_target_dir(file_path, working_dir, data_root)
    else:
        cwd = _target_dir(command, working_dir, data_root)
    payload = _stdin_payload(row, command, content)
    feed: dict[str, Any] = {}
    if payload is not None:
        feed = {"input": payload, "encoding": "utf-8", "errors": "replace"}
    started = time.monotonic()
    proof: str | None = None

    try:
        argv, env, proof = _frozen_launch(argv)
        if env is not None:
            feed = {**feed, "env": env}
        proc = subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            **feed,
        )
    except subprocess.TimeoutExpired:
        elapsed = _elapsed_ms(started)
        if _on_error(row) != "deny":
            return None
        return PredicateResult(
            scar_id=scar_id,
            name=name,
            passed=False,
            reason=_redact(
                f"{label} could not be verified: the check timed out after "
                f"{timeout:.1f}s (on_error=deny)."
            ),
            returncode=None,
            elapsed_ms=elapsed,
        )
    except OSError as exc:
        elapsed = _elapsed_ms(started)
        if _on_error(row) != "deny":
            return None
        return PredicateResult(
            scar_id=scar_id,
            name=name,
            passed=False,
            reason=_redact(
                f"{label} could not be verified: the check could not be executed "
                f"({_excerpt(exc) or type(exc).__name__}; on_error=deny)."
            ),
            returncode=None,
            elapsed_ms=elapsed,
        )
    except Exception as exc:  # never let a predicate kill the caller
        elapsed = _elapsed_ms(started)
        if _on_error(row) != "deny":
            return None
        return PredicateResult(
            scar_id=scar_id,
            name=name,
            passed=False,
            reason=_redact(
                f"{label} could not be verified: unexpected error running the "
                f"check ({type(exc).__name__}; on_error=deny)."
            ),
            returncode=None,
            elapsed_ms=elapsed,
        )

    finally:
        never_ran = _never_ran(proof)

    elapsed = _elapsed_ms(started)
    returncode = getattr(proc, "returncode", None)
    if returncode == 0 and never_ran:
        # Exit 0 from a check that never started is not a pass.
        _log.warning("scar check %s never ran (on_error=%s)", label, _on_error(row))
        if _on_error(row) != "deny":
            return None
        return PredicateResult(
            scar_id=scar_id,
            name=name,
            passed=False,
            reason=_redact(
                f"{label} could not be verified: the check never ran "
                f"(on_error=deny)."
            ),
            returncode=None,
            elapsed_ms=elapsed,
        )
    if returncode == 0:
        return None

    detail = _excerpt(getattr(proc, "stderr", None)) or _excerpt(getattr(proc, "stdout", None))
    reason = f"{label} FAILED (exit {returncode}): {detail or 'check produced no output'}"
    return PredicateResult(
        scar_id=scar_id,
        name=name,
        passed=False,
        reason=_redact(reason),
        returncode=returncode if isinstance(returncode, int) else None,
        elapsed_ms=elapsed,
    )


# ── entry point ──────────────────────────────────────────────────────


def evaluate(command: str = "", *, data_root: Path | str,
             working_dir: Path | str | None = None,
             tool: str = DEFAULT_TOOL,
             file_path: Path | str | None = None,
             content: str | None = None) -> Optional[PredicateResult]:
    """Evaluate every enabled predicate against this call.

    `command` is what a shell tool is about to run; for ``write_file`` and
    ``edit_file``, `tool` names the tool and `file_path`/`content` carry the
    target path and the new content. Rows gate only the tools they list, so a
    shell predicate never fires on a file write and vice versa.

    Returns None when nothing objected (or nothing matched, or the engine is
    opted out), else the first ``PredicateResult`` with ``passed=False``.
    Never raises.
    """
    try:
        return _evaluate(
            command,
            data_root=data_root,
            working_dir=working_dir,
            tool=tool,
            file_path=file_path,
            content=content,
        )
    except Exception:
        return None


def _evaluate(command: str, *, data_root: Path | str,
              working_dir: Path | str | None,
              tool: str = DEFAULT_TOOL,
              file_path: Path | str | None = None,
              content: str | None = None) -> Optional[PredicateResult]:
    if _as_text(os.environ.get(OPT_OUT_ENV)).strip() == "0":
        return None  # explicit opt-out: the engine is silent

    tool_name = _tool_name(tool)
    file_mode = tool_name not in SHELL_TOOLS
    command_text = _as_text(command)
    if not file_mode and not command_text.strip():
        return None

    variants = _command_variants(command_text)
    active_ids = _active_scar_ids(data_root)  # None: no ledger, gate nothing

    for row in load_predicates(data_root):
        try:
            if row.get("enabled", True) is False:
                continue
            if active_ids is not None and _scar_id_key(row.get("scar_id")) not in active_ids:
                continue  # a retired scar's predicate no longer fires
            if not _row_applies_to_tool(row, tool_name):
                continue
            if file_mode:
                # a file row's command_regex is optional: when the row and the
                # command both say something, the trigger must still match.
                if command_text.strip() and not any(
                    _regex_matches(row.get("command_regex"), v) for v in variants
                ):
                    continue
                if not _file_scope_matches(row, file_path):
                    continue
            else:
                if not any(_regex_matches(row.get("command_regex"), v) for v in variants):
                    continue
                if not _path_scope_matches(row.get("path_contains"), command_text, working_dir):
                    continue
            argv = _build_check_cmd(row.get("check_cmd"))
            if not argv:
                continue  # a predicate with no runnable check gates nothing
            result = _run_check(
                row,
                argv,
                command_text,
                working_dir,
                data_root,
                file_path=file_path,
                content=content,
                file_mode=file_mode,
            )
        except Exception:
            continue  # one broken row never blocks the rest
        if result is not None:
            return result
    return None


# ── the file-write gate ──────────────────────────────────────────────

FILE_WRITE_TOOLS = ("write_file", "edit_file")


def _file_write_content(tool_name: str, tool_input: dict) -> Any:
    """The new content of the act: `content` for write_file, `new_str` for
    edit_file (with `new_string` as its older spelling)."""
    if tool_name == "edit_file":
        content = tool_input.get("new_str")
        return tool_input.get("new_string") if content is None else content
    return tool_input.get("content")


def check_file_write(data_root: Path | str, tool_name: Any, tool_input: Any,
                     working_dir: Path | str | None = None) -> Optional[str]:
    """Gate a file write through the body's scar predicates.

    Returns a `[BLOCKED ...]` message when a predicate objects, else None.
    Only ``write_file`` and ``edit_file`` are gated, and only the keywords the
    engine actually accepts are passed: an engine that predates the file seam
    still gets its call rather than a TypeError. Never raises.
    """
    try:
        if tool_name not in FILE_WRITE_TOOLS:
            return None
        if not isinstance(tool_input, dict):
            return None
        path = tool_input.get("path") or tool_input.get("file_path") or ""
        content = _file_write_content(tool_name, tool_input)
        wanted = {"data_root": data_root, "working_dir": working_dir,
                  "tool": tool_name, "file_path": path, "content": content}
        params = inspect.signature(evaluate).parameters
        if not any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
            wanted = {k: v for k, v in wanted.items() if k in params}
        result = evaluate("", **wanted)
        if result is None or getattr(result, "passed", True) is not False:
            return None
        scar_id = getattr(result, "scar_id", None) or "scar"
        reason = getattr(result, "reason", None) or "the predicate failed"
        return (f"[BLOCKED] {tool_name} — scar {scar_id} refused this write to "
                f"{path or 'the file'}: {reason}")
    except Exception:
        return None
