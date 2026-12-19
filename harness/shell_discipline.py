"""SHELL DISCIPLINE — the two deterministic rungs behind the shell prompt
(docs/SPEC_shell_discipline.md).

The prompt asks the mind to prefer versioned scripts and named
`commands/<name>.json` recipes over sprawling inline one-liners, and that
instruction drifts across long sessions and model swaps. This module is the
runtime gate behind it:

1. **Rung 1 — inline-script ceiling:** refuse oversized inline interpreter
   payloads (`python -c`, `bash -c`, `node -e`, `pwsh -Command`, ...),
   oversized heredocs, and long mutating command chains, while leaving short
   read-only probes frictionless.
2. **Rung 2 — recipe-first shadowing:** when a raw command matches a pattern
   that an active (non-stale) recipe owns, refuse it and name the recipe.

Two invariants matter here:

- A discipline block is **advisory, not security**: the caller never invokes
  this gate for a `deny` or `defcon` verdict, so a security verdict is never
  softened, masked, or replaced.
- A block is **cheap to recover from**: it names `write_file` and
  `commands/<name>.json` so the mind pivots immediately instead of retrying.

Both rungs are OFF by default (2026-12-18: they refused ordinary work on
every brain, and a short-lived gate is not security). Switch them on with
`AEDELGARD_SHELL_DISCIPLINE=1` (`true`/`on`/`yes` also work).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

# ── default ceilings (all overridable by env) ───────────────────────────

INLINE_MAX_CHARS = 240
INLINE_MAX_LINES = 3
HEREDOC_MAX_LINES = 5
HEREDOC_MAX_CHARS = 300
MUTATING_MAX_STAGES = 3
GREEN_MAX_STAGES = 8
MAX_SHADOWS = 16
MAX_SHADOW_CHARS = 200

ENV_ENABLED = "AEDELGARD_SHELL_DISCIPLINE"
ENV_INLINE_MAX_CHARS = "AEDELGARD_INLINE_MAX_CHARS"
ENV_INLINE_MAX_LINES = "AEDELGARD_INLINE_MAX_LINES"
ENV_HEREDOC_MAX_LINES = "AEDELGARD_HEREDOC_MAX_LINES"
ENV_HEREDOC_MAX_CHARS = "AEDELGARD_HEREDOC_MAX_CHARS"
ENV_MUTATING_MAX_STAGES = "AEDELGARD_MUTATING_MAX_STAGES"
ENV_GREEN_MAX_STAGES = "AEDELGARD_GREEN_MAX_STAGES"

_ENABLED_VALUES = ("1", "true", "on", "yes")

INLINE_PREFIX = "[BLOCKED:shell-discipline]"
SHADOW_PREFIX = "[BLOCKED:recipe-shadow]"

_GUIDANCE = (
    "Put the logic in a file with write_file and run the file, or wrap it in a "
    "commands/<name>.json recipe and call run_shell(recipe=\"<name>\")."
)

_INTERP_RE = re.compile(
    r"^(?:python[\d.]*|py|node|ruby|perl|bash|sh|zsh|pwsh|powershell)$")
_WRAPPER_WORDS = frozenset(
    {"sudo", "doas", "env", "nohup", "exec", "command", "time"})
_PAYLOAD_FLAGS = frozenset({"-c", "-e", "-command", "-encodedcommand"})
_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=\S*$")
_HEREDOC_RE = re.compile(
    r"(?<!<)<<(?P<dash>-?)(?!<)\s*(?P<q>['\"]?)(?P<d>[A-Za-z_][\w.-]*)(?P=q)")


# ── configuration ───────────────────────────────────────────────────────


def is_enabled() -> bool:
    """True only when the discipline switch is explicitly on."""
    raw = os.environ.get(ENV_ENABLED)
    return raw is not None and raw.strip().lower() in _ENABLED_VALUES


def _int_env(name: str, default: int) -> int:
    """A positive integer from the environment, else the default."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


# ── small text helpers ──────────────────────────────────────────────────


def _normalize(text: str) -> str:
    """Collapse runs of whitespace so a pattern is compared to command shape."""
    return " ".join(str(text or "").split())


def _basename(word: str) -> str:
    """The last path component of a command word, lower-cased."""
    return word.replace("\\", "/").rsplit("/", 1)[-1].lower()


def _unquote(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        return text[1:-1]
    return text


def _split_stages(command: str) -> list:
    """Split a command into chain stages, quote-aware.

    `&&`, `||`, `;`, a lone `&`, and a newline end a stage; a pipe (`|`) does
    not, because a pipeline is one stage. Quoted data is never split."""
    out: list = []
    buf: list = []
    quote = None
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if quote:
            if ch == "\\" and i + 1 < n:
                buf.append(ch)
                buf.append(command[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            buf.append(ch)
            i += 1
            continue
        if ch in "'\"":
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if command.startswith("&&", i) or command.startswith("||", i):
            out.append("".join(buf))
            buf = []
            i += 2
            continue
        if ch in ";&\n":
            out.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    out.append("".join(buf))
    return [s.strip() for s in out if s.strip()]


def _heredoc_slices(command: str) -> list:
    """`(op_line, delimiter, body_lines)` for every heredoc in `command`."""
    lines = command.split("\n")
    found: list = []
    i = 0
    while i < len(lines):
        op = lines[i]
        i += 1
        match = _HEREDOC_RE.search(op)
        if not match:
            continue
        delim = match.group("d")
        dash = bool(match.group("dash"))
        body: list = []
        while i < len(lines):
            current = lines[i].lstrip("\t") if dash else lines[i]
            if current.strip() == delim:
                break
            body.append(lines[i])
            i += 1
        found.append((op, delim, body))
        i += 1
    return found


def _mask_heredoc_bodies(command: str) -> str:
    """`command` with every heredoc body line dropped, so body text can never
    masquerade as chain stages."""
    lines = command.split("\n")
    out: list = []
    i = 0
    while i < len(lines):
        op = lines[i]
        out.append(op)
        i += 1
        match = _HEREDOC_RE.search(op)
        if not match:
            continue
        delim = match.group("d")
        dash = bool(match.group("dash"))
        while i < len(lines):
            current = lines[i].lstrip("\t") if dash else lines[i]
            if current.strip() == delim:
                out.append(lines[i])
                i += 1
                break
            i += 1
    return "\n".join(out)


# ── Rung 1: the inline-script ceiling ───────────────────────────────────


def _payload_flag_index(tokens: list):
    """Index of the payload flag in one stage, or None when the stage is not
    an inline interpreter invocation (a file-based run has no such flag)."""
    i = 0
    n = len(tokens)
    while i < n:
        word = tokens[i]
        base = _basename(word)
        if base in _WRAPPER_WORDS or _ASSIGN_RE.match(word):
            i += 1
            continue
        break
    if i >= n or not _INTERP_RE.match(_basename(tokens[i])):
        return None
    j = i + 1
    while j < n:
        word = tokens[j].lower()
        if word in _PAYLOAD_FLAGS:
            return j
        if not word.startswith("-"):
            return None
        j += 1
    return None


def _stage_payload(stage: str):
    """The raw inline payload of one stage (quote-stripped), or None when the
    stage is not an inline interpreter invocation. The payload is taken RAW
    from the stage, never re-joined from tokens: a re-join would collapse the
    newlines that are the whole point of the line ceiling."""
    tokens = stage.split()
    index = _payload_flag_index(tokens)
    if index is None:
        return None
    pos = 0
    for token in tokens[:index + 1]:
        found = stage.find(token, pos)
        if found < 0:
            return None
        pos = found + len(token)
    payload = stage[pos:].lstrip()
    if payload.startswith("="):
        payload = payload[1:].lstrip()
    return _unquote(payload)


def _inline_payloads(command: str) -> list:
    """Every inline interpreter payload in a command, quote-stripped."""
    payloads: list = []
    for stage in _split_stages(command):
        payload = _stage_payload(stage)
        if payload:
            payloads.append(payload)
    return payloads


def _inline_reason(command: str):
    max_chars = _int_env(ENV_INLINE_MAX_CHARS, INLINE_MAX_CHARS)
    max_lines = _int_env(ENV_INLINE_MAX_LINES, INLINE_MAX_LINES)
    for payload in _inline_payloads(command):
        chars = len(payload)
        lines = payload.count("\n") + 1
        if chars > max_chars or lines > max_lines:
            return (
                f"{INLINE_PREFIX} Inline script refused: {chars} chars / "
                f"{lines} lines (ceiling {max_chars} chars, {max_lines} lines). "
                f"{_GUIDANCE}")
    return None


def _heredoc_reason(command: str):
    max_lines = _int_env(ENV_HEREDOC_MAX_LINES, HEREDOC_MAX_LINES)
    max_chars = _int_env(ENV_HEREDOC_MAX_CHARS, HEREDOC_MAX_CHARS)
    for _op, delim, body in _heredoc_slices(command):
        chars = len("\n".join(body))
        if len(body) > max_lines or chars > max_chars:
            return (
                f"{INLINE_PREFIX} Heredoc '{delim}' refused: {len(body)} lines / "
                f"{chars} chars (ceiling {max_lines} lines, {max_chars} chars). "
                f"{_GUIDANCE}")
    return None


def _all_green(stages: list, tier) -> bool:
    """True when every stage is read-only work (a green tier covers them all)."""
    if tier == "green":
        return True
    try:
        from harness.safety import classify_command
    except Exception:
        return False
    for stage in stages:
        try:
            if classify_command(stage) != "green":
                return False
        except Exception:
            return False
    return True


def _chain_reason(command: str, tier):
    stages = _split_stages(_mask_heredoc_bodies(command))
    if len(stages) <= 1:
        return None
    if _all_green(stages, tier):
        limit = _int_env(ENV_GREEN_MAX_STAGES, GREEN_MAX_STAGES)
        if len(stages) <= limit:
            return None
        return (
            f"{INLINE_PREFIX} Read-only chain refused: {len(stages)} stages "
            f"(ceiling {limit} green stages). {_GUIDANCE}")
    limit = _int_env(ENV_MUTATING_MAX_STAGES, MUTATING_MAX_STAGES)
    if len(stages) <= limit:
        return None
    return (
        f"{INLINE_PREFIX} Command chain refused: {len(stages)} stages and at "
        f"least one is not read-only (ceiling {limit} stages). {_GUIDANCE}")


def check_inline_ceiling(command, tier=None):
    """The Rung 1 refusal for `command`, or None when it is within the ceiling."""
    if not is_enabled():
        return None
    if tier in ("deny", "defcon"):
        return None
    if not isinstance(command, str) or not command.strip():
        return None
    for check in (_inline_reason, _heredoc_reason):
        reason = check(command)
        if reason:
            return reason
    return _chain_reason(command, tier)


# ── Rung 2: recipe-first shadowing ──────────────────────────────────────


def _shadow_matches(pattern: str, command: str, normalized: str) -> bool:
    """True when one recipe shadow pattern owns `command`."""
    if not isinstance(pattern, str) or not pattern.strip():
        return False
    if pattern.startswith("re:"):
        body = pattern[3:]
        if not body.strip():
            return False
        try:
            if re.search(body, command):
                return True
            return normalized != command and bool(re.search(body, normalized))
        except re.error:
            return False
    plain = _normalize(pattern)
    if not plain:
        return False
    try:
        owned = re.compile(r"(?<!\w)" + re.escape(plain) + r"(?!\w)")
    except re.error:
        return False
    return bool(owned.search(normalized))


def _shadow_reason(name: str, pattern: str) -> str:
    return (f"{SHADOW_PREFIX} Command matches recipe '{name}' "
            f"(pattern: '{pattern}'). Use run_shell(recipe=\"{name}\") instead.")


def active_shadows(commands_dir) -> list:
    """`(name, shadows)` for every active (non-stale) recipe that owns patterns.

    Broken or stale recipes are skipped, never raised: this gate is advisory."""
    if commands_dir is None:
        return []
    try:
        cdir = Path(commands_dir)
        if not cdir.is_dir():
            return []
        from harness import reflex_arc
    except Exception:
        return []
    found: list = []
    for path in sorted(cdir.glob("*.json")):
        try:
            recipe = reflex_arc.load_recipe(cdir, path.stem)
        except Exception:
            continue
        if recipe.get("stale"):
            continue
        shadows = recipe.get("shadows") or []
        if not shadows:
            continue
        found.append((str(recipe.get("name") or path.stem), list(shadows)))
    return found


def check_recipe_shadow(command, commands_dir=None):
    """The Rung 2 refusal for `command`, or None when no active recipe owns it."""
    if not is_enabled():
        return None
    if not isinstance(command, str) or not command.strip():
        return None
    normalized = _normalize(command)
    for name, shadows in active_shadows(commands_dir):
        for pattern in shadows:
            if _shadow_matches(pattern, command, normalized):
                return _shadow_reason(name, pattern)
    return None


# ── the combined gate ───────────────────────────────────────────────────


def check(command, commands_dir=None, memory_dir=None, tier=None):
    """The discipline refusal for `command`, or None when both rungs allow it.

    Recipe-first shadowing is consulted before the inline ceiling, so an owned
    command always points at its recipe instead of a generic script warning."""
    if not is_enabled():
        return None
    if not isinstance(command, str) or not command.strip():
        return None
    if tier in ("deny", "defcon"):
        return None
    if commands_dir is None and memory_dir is not None:
        commands_dir = _commands_dir(memory_dir)
    reason = check_recipe_shadow(command, commands_dir=commands_dir)
    if reason:
        return reason
    return check_inline_ceiling(command, tier=tier)


def _commands_dir(memory_dir):
    """The commands dir for a memory dir, resolved exactly like the body does."""
    try:
        from harness import reflex_arc
        return reflex_arc.commands_dir(memory_dir)
    except Exception:
        return None


def check_for_memory(command, memory_dir, tier=None):
    """The discipline refusal for `command` against this body's own armoury."""
    return check(command, memory_dir=memory_dir, tier=tier)
