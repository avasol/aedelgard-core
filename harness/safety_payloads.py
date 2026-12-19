"""THE OPENED SUBSTITUTION (2026-11-29) — what hidden text RUNS, read for safety.py.

Measured against the shipped gate: `echo $(rm -rf ~)`, `` echo `rm -rf ~` ``,
`cat <(rm -rf ~)`, `x=rm; $x -rf ~` and
`python3 -c "import shutil; shutil.rmtree(...)"` were all YELLOW (runs, notice
only) while bare `rm -rf ~` is defcon. The adjudicator that could raise them
ships disabled, so the tripwire was the only layer.

Three readers, all pure and never raising:

* ``substitution_bodies`` — the bodies of $(...), `...`, <(...) and >(...),
  which safety.classify_command now scores as OP (strictly raising). Text in
  single quotes does not expand and is skipped, so a quoted `$(...)` in a
  commit message stays data.
* ``VARIABLE_VERB`` — a bare variable as the verb: what runs cannot be read
  from the text, so it is red. A variable used as a path prefix
  (`$VENV/bin/python -m pytest`) is not matched.
* ``payload_destructive`` — interpreter inline code that deletes files, or
  spawns a process naming a destructive verb. `print(...)` and
  `subprocess.run(['ls'])` stay everyday work (tests/test_i035_*).

Guarded by tests/test_safety_opened_substitution.py.

POWERSHELL IS NOT SH (2026-12-19). VARIABLE_VERB was also applied to the
payload of `powershell -Command "..."`, so every read-only probe that kept a
file in a variable (`$t = Get-Content f; $t.Count`) raised a red card: 24 of
one body's 51 red cards in 17 days, every one approved. In PowerShell a bare
`$x` only OUTPUTS its value; text runs through the call and dot-source
operators (`& $x`, `. $x`), a method that invokes or destroys (`.Invoke(`,
`.Delete(`, `::Create(`), or Invoke-Expression (red in safety.py already).
So inside a PowerShell payload safety.py skips VARIABLE_VERB and uses:

* ``ps_statement_bodies`` — what each statement RUNS once its leading
  groupers and assignments are stripped (`(`, `@(`, `$(`, `$v =`,
  `${v} +=`, `[string]$v =`, `$a, $b =`), classified as a command.
* ``ps_runs_hidden`` — the call/dot operators and invoking methods: red.

Guarded by tests/test_safety_powershell_expressions.py.
"""
from __future__ import annotations

import re

__all__ = ["substitution_bodies", "VARIABLE_VERB", "payload_destructive",
           "ps_statement_bodies", "ps_runs_hidden"]


def substitution_bodies(cmd: str) -> list[str]:
    """Bodies of $(...), `...`, <(...) and >(...) outside single quotes.

    An unbalanced body runs to the end of the string (the strict reading:
    more is scored, never less). `$((` arithmetic is not a body."""
    out: list[str] = []
    try:
        i, n, in_sq, in_dq = 0, len(cmd), False, False
        while i < n:
            ch = cmd[i]
            if in_sq:
                if ch == "'":
                    in_sq = False
                i += 1
                continue
            if ch == "\\":
                i += 2
                continue
            if ch == "'" and not in_dq:
                in_sq = True
                i += 1
                continue
            if ch == '"':
                in_dq = not in_dq
                i += 1
                continue
            if ch == "`":
                j = cmd.find("`", i + 1)
                end = n if j < 0 else j
                out.append(cmd[i + 1:end])
                i = end + 1
                continue
            opens = ch == "$" or (ch in "<>" and not in_dq)
            if opens and cmd[i + 1:i + 2] == "(" and cmd[i + 2:i + 3] != "(":
                depth, j = 1, i + 2
                while j < n and depth:
                    if cmd[j] == "(":
                        depth += 1
                    elif cmd[j] == ")":
                        depth -= 1
                    j += 1
                out.append(cmd[i + 2:j - 1] if depth == 0 else cmd[i + 2:])
                i = j
                continue
            i += 1
    except Exception:
        pass
    return out


VARIABLE_VERB = re.compile(
    r"^[\s({!]*(?:(?:do|then|else|time|exec|command)\s+)*"
    r"(?:\w+=\S*\s+)*[\"']?\$\{?[\w@*#?]+\}?[\"']?(?:\s|$)")

# Deleting a file from inline code is red on sight.
_PAYLOAD_DELETES = re.compile(
    r"shutil\.rmtree|\bos\.(?:remove|unlink|rmdir|removedirs)\b|"
    r"\.(?:unlink|rmdir|rmtree)\s*\(|\b(?:rm|rmdir|unlink)Sync\b|"
    r"\bfs\.(?:rm|rmdir|unlink)\b|FileUtils\.rm|\b(?:unlink|rmtree)\b")

# Spawning a process is everyday work — unless it names a destroyer.
_PAYLOAD_SPAWNS = re.compile(
    r"\bsubprocess\b|\bos\.(?:system|popen|exec\w*|spawn\w*)\b|"
    r"\bchild_process\b|\b(?:system|exec|passthru|shell_exec)\s*\(|\bqx\b")
_DESTRUCTIVE_VERB = re.compile(
    r"(?<![\w.-])(?:rm|rmdir|shred|mkfs[\w.]*|dd|truncate|wipefs|"
    r"chmod|chown)(?![\w.-])")


def payload_destructive(payload: str) -> bool:
    """True if interpreter code deletes files or spawns a destructive verb."""
    try:
        if _PAYLOAD_DELETES.search(payload):
            return True
        return bool(_PAYLOAD_SPAWNS.search(payload)
                    and _DESTRUCTIVE_VERB.search(payload))
    except Exception:
        return False


# ── PowerShell payloads ─────────────────────────────────────────────────
_PS_LEAD = re.compile(
    r"^\s*(?:[@$]?\(|(?:\[[\w.\[\]]+\]\s*)?\$\{?[\w:]+\}?"
    r"(?:\s*,\s*\$\{?[\w:]+\}?)*\s*[-+*/]?=(?!=))\s*")
_PS_CALL_OPERATOR = re.compile(r"(?:^|[\s;{(|])[&.]\s*[$({]")
_PS_INVOKING_METHOD = re.compile(
    r"(?i)(?:\.|::)\s*(?:Invoke\w*|Delete\w*|MoveTo|Kill|Start|Create)\s*\(")


def _ps_statement_body(segment: str) -> str:
    """`segment` with its leading groupers and assignments removed."""
    s = segment.strip()
    for _ in range(8):
        m = _PS_LEAD.match(s)
        if not m or not m.group(0):
            break
        s = s[m.end():]
    return s.strip()


def ps_statement_bodies(segments) -> list[str]:
    """What each PowerShell statement runs, where a grouper or assignment hid it."""
    out: list[str] = []
    try:
        for seg in segments:
            body = _ps_statement_body(seg)
            if body and body != seg.strip():
                out.append(body)
    except Exception:
        pass
    return out


def ps_runs_hidden(payload: str) -> bool:
    """True when a PowerShell payload runs text that cannot be read here."""
    try:
        return bool(_PS_CALL_OPERATOR.search(payload)
                    or _PS_INVOKING_METHOD.search(payload))
    except Exception:
        return True
