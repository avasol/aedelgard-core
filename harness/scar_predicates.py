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
  * ``shell=True`` is never used; the command list is executed verbatim.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

__all__ = ["PredicateResult", "load_predicates", "evaluate"]

CONFIG_RELPATH = Path("config") / "scar_predicates.json"
OPT_OUT_ENV = "AEDELGARD_SCAR_PREDICATES"

MIN_TIMEOUT_S = 0.5
MAX_TIMEOUT_S = 60.0
DEFAULT_TIMEOUT_S = 10.0

_REASON_EXCERPT = 300

# `git -C <dir>` (also `git --git-dir=…` style flags before it) — the repo the
# command actually targets, which need not be the current working directory.
_GIT_C_RE = re.compile(
    r"\bgit\b(?:\s+-{1,2}[^\s;&|]+)*\s+-C\s*(?:=\s*)?(?P<dir>\"[^\"]*\"|'[^']*'|[^\s;&|]+)"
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
    """`path_contains` is satisfied by the git -C target, the working dir, or
    the command text itself. An absent/empty filter list scopes nothing."""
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

    haystacks = [h for h in [_as_text(working_dir)] + _git_c_dirs(command) + [command] if h]
    for needle in needles:
        for hay in haystacks:
            if needle in hay.lower():
                return True
    return False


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


def _build_check_cmd(value: Any) -> list[str]:
    """`check_cmd` as an argv list, with ``{python}`` expanded to this
    interpreter. A row with no usable command yields ``[]`` (skipped)."""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)) or not value:
        return []
    argv: list[str] = []
    for part in value:
        if not isinstance(part, str):
            return []
        argv.append(part.replace("{python}", sys.executable))
    if not argv or not argv[0]:
        return []
    return argv


def _target_dir(command: str, working_dir: Path | str | None,
                data_root: Path | str | None) -> str | None:
    """cwd for the check: the git -C target, else working_dir, else data_root —
    taking the first that actually exists as a directory."""
    candidates: list[str] = _git_c_dirs(command)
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
               data_root: Path | str | None) -> Optional[PredicateResult]:
    """Run one predicate's check. None means 'no objection'."""
    scar_id = _as_text(row.get("scar_id")).strip() or "?"
    name = _as_text(row.get("name")).strip()
    label = _label(scar_id, name)
    timeout = _clamp_timeout(row.get("timeout_s", DEFAULT_TIMEOUT_S))
    cwd = _target_dir(command, working_dir, data_root)
    started = time.monotonic()

    try:
        proc = subprocess.run(
            argv,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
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

    elapsed = _elapsed_ms(started)
    returncode = getattr(proc, "returncode", None)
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


def evaluate(command: str, *, data_root: Path | str,
             working_dir: Path | str | None = None) -> Optional[PredicateResult]:
    """Evaluate every enabled predicate against `command`.

    Returns None when nothing objected (or nothing matched, or the engine is
    opted out), else the first ``PredicateResult`` with ``passed=False``.
    Never raises.
    """
    try:
        return _evaluate(command, data_root=data_root, working_dir=working_dir)
    except Exception:
        return None


def _evaluate(command: str, *, data_root: Path | str,
              working_dir: Path | str | None) -> Optional[PredicateResult]:
    if _as_text(os.environ.get(OPT_OUT_ENV)).strip() == "0":
        return None  # explicit opt-out: the engine is silent

    command_text = _as_text(command)
    if not command_text.strip():
        return None

    variants = _command_variants(command_text)
    for row in load_predicates(data_root):
        try:
            if row.get("enabled", True) is False:
                continue
            if not any(_regex_matches(row.get("command_regex"), v) for v in variants):
                continue
            if not _path_scope_matches(row.get("path_contains"), command_text, working_dir):
                continue
            argv = _build_check_cmd(row.get("check_cmd"))
            if not argv:
                continue  # a predicate with no runnable check gates nothing
            result = _run_check(row, argv, command_text, working_dir, data_root)
        except Exception:
            continue  # one broken row never blocks the rest
        if result is not None:
            return result
    return None
