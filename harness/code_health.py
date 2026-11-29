"""Code-Health Ratchet (adapted from NousResearch/hermes-agent, MIT License).

Enforces structural ceilings and AST hygiene rules across `harness/`, `tower/`,
and `tests/`:

1. Structural Ratchet Ceilings (`harness/` and `tower/`):
   - Default caps for new code:
     * File length: `DEFAULT_FILE_LINES_CAP = 1500`
     * Function length: `DEFAULT_FUNC_LINES_CAP = 200`
     * Function control-flow nesting depth: `DEFAULT_NESTING_CAP = 6`
   - Pre-existing oversized units on `main` are locked at their exact current
     measurement (`FILE_LINE_CEILINGS`, `FUNC_LINE_CEILINGS`,
     `FUNC_NESTING_CEILINGS`) so they may only shrink, never grow.

2. AST Hygiene Rules:
   - `HX006`: `subprocess.run/call/check_call/check_output` and `urlopen` in
     `harness/` or `tower/` must pass an explicit `timeout=` keyword argument
     (or unpack `**kwargs`).
   - `HX010`: `bool(os.getenv(...))` and `bool(os.environ.get(...))` are banned
     in `harness/` and `tower/` because `bool("false") == True`.
   - `HX013`: wall-clock `time.sleep(>= 0.5)` in `tests/` (outside the frozen
     legacy test allowlist) is banned unless explicitly waived.
    - `HX014`: semicolon-packed multi-statement lines in `harness/` and `tower/`
      are banned (tokenized `;` operators only, so strings/comments are
      ignored), except for frozen legacy per-file ceilings that may only shrink.

3. Waiver Syntax:
   - `# health: allow <RULE> -- <non-empty reason>` on the call line.
   - Bare `# noqa` never waives a code-health rule, and a `# health: allow`
     comment without `-- <reason>` is flagged as an invalid waiver.
"""
from __future__ import annotations

import ast
import io
import re
import tokenize
from pathlib import Path
from typing import Mapping

DEFAULT_FILE_LINES_CAP = 1500
DEFAULT_FUNC_LINES_CAP = 200
DEFAULT_NESTING_CAP = 6

# Pre-existing oversized files on main — locked as ceilings that can only shrink.
FILE_LINE_CEILINGS: dict[str, int] = {
    "harness/agent.py": 3494,
    "harness/extensions.py": 1601,
    "harness/palace.py": 2219,
    "harness/providers.py": 2188,
    "harness/scheduler.py": 1538,
    "harness/tools.py": 1728,
    "tower/app.py": 3241,
}

# Pre-existing oversized functions on main — locked as ceilings that can only shrink.
FUNC_LINE_CEILINGS: dict[str, int] = {
    "harness/agent.py:__init__": 211,
    "harness/agent.py:_respond_inner": 876,
    "harness/commands.py:_h_drone": 216,
    "harness/drone_win.py:spawn": 302,
    "harness/extensions.py:_load_extension": 222,
    "harness/palace.py:add_drawer": 222,
    "harness/palace.py:search": 201,
    "harness/scheduler.py:_drone_bell_loop": 271,
    "harness/tools.py:_execute_tool_inner": 250,
    "tower/app.py:create_tower": 3115,
    "tower/app.py:api_setup": 328,
    "tower/edge.py:register_edge": 559,
}

# Pre-existing deep-nesting functions on main — locked as ceilings that can only shrink.
FUNC_NESTING_CEILINGS: dict[str, int] = {
    "harness/adjudicator.py:_human_section": 8,
    "harness/agent.py:_respond_inner": 7,
    "harness/drone_win.py:spawn": 7,
    "harness/providers.py:_has_user_images": 7,
    "harness/providers.py:_anthropic_messages_to_gemini": 7,
    "harness/scheduler.py:_drone_bell_loop": 10,
}

# Legacy test files with pre-existing wall-clock sleeps >= 0.5s (count ceiling).
HX013_LEGACY_CEILINGS: dict[str, int] = {
    "tests/test_drone_win_live.py": 1,
    "tests/test_loop_watch.py": 7,
    "tests/test_reins.py": 1,
    "tests/test_security_adjudicator.py": 1,
    "tests/test_tower_pushes_browser.py": 1,
    "tests/test_tower_pushes_turns_browser.py": 1,
}

# Pre-existing semicolon-packed lines in harness/ and tower/ — frozen ceilings
# (counted per line, not per token) that may only shrink, never grow.
HX014_LEGACY_SEMICOLON_CEILINGS: dict[str, int] = {
    "harness/palace.py": 5,
    "harness/kin_drop.py": 4,
    "harness/tools.py": 4,
    "harness/agent.py": 3,
    "harness/kinlink.py": 2,
    "harness/providers.py": 2,
    "tower/app.py": 2,
}

_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)
_BLOCKS = (
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.Try,
    ast.With,
    ast.AsyncWith,
    ast.Match,
)
_TRY_STAR = getattr(ast, "TryStar", None)
if _TRY_STAR is not None:
    _BLOCKS = (*_BLOCKS, _TRY_STAR)

_WAIVER_RE = re.compile(
    r"#\s*health:\s*allow\s+(?P<rule>HX\d{3})\b(?:\s*--\s*(?P<why>\S.*))?",
    re.IGNORECASE,
)


def _child_blocks(node: ast.AST):
    for name in ("body", "orelse", "finalbody"):
        yield getattr(node, name, None) or []
    for handler in getattr(node, "handlers", None) or []:
        yield handler.body
    for case in getattr(node, "cases", None) or []:
        yield case.body


def nesting_depth(stmts: list[ast.stmt], depth: int = 0) -> int:
    """Return maximum control-flow nesting depth inside `stmts` (`elif` stays flat)."""
    deepest = depth
    for stmt in stmts:
        if isinstance(stmt, (*_FUNCS, ast.ClassDef)) or not isinstance(stmt, _BLOCKS):
            continue
        for index, block in enumerate(_child_blocks(stmt)):
            is_elif = (
                isinstance(stmt, ast.If)
                and index == 1
                and len(block) == 1
                and isinstance(block[0], ast.If)
                and block[0].col_offset == stmt.col_offset
            )
            deepest = max(
                deepest, nesting_depth(block, depth if is_elif else depth + 1)
            )
    return deepest


def _line_waiver(lines: list[str], lineno: int, rule_id: str) -> tuple[bool, str | None]:
    """Return (is_waived, invalid_waiver_error) for 1-based `lineno` and `rule_id`."""
    if lineno < 1 or lineno > len(lines):
        return False, None
    line = lines[lineno - 1]
    for match in _WAIVER_RE.finditer(line):
        if match.group("rule").upper() == rule_id.upper():
            why = (match.group("why") or "").strip()
            if not why:
                return False, (
                    f"invalid waiver for {rule_id.upper()} (missing `-- <why>`)"
                )
            return True, None
    return False, None


def _call_qualname(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        if isinstance(func.value, ast.Name):
            return f"{func.value.id}.{func.attr}"
        if (
            isinstance(func.value, ast.Attribute)
            and isinstance(func.value.value, ast.Name)
        ):
            return f"{func.value.value.id}.{func.value.attr}.{func.attr}"
    return ""


def _is_env_get_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    qname = _call_qualname(node)
    return qname in ("getenv", "os.getenv", "environ.get", "os.environ.get")


def _check_prod_file(
    rel: str,
    lines: list[str],
    tree: ast.AST,
    file_ceilings: Mapping[str, int],
    func_ceilings: Mapping[str, int],
    nesting_ceilings: Mapping[str, int],
) -> list[str]:
    violations: list[str] = []
    f_cap = file_ceilings.get(rel, DEFAULT_FILE_LINES_CAP)
    if len(lines) > f_cap:
        violations.append(
            f"{rel}: file length {len(lines)} > ceiling {f_cap}"
        )

    for node in ast.walk(tree):
        if isinstance(node, _FUNCS):
            key = f"{rel}:{node.name}"
            flen = (node.end_lineno or node.lineno) - node.lineno + 1
            fn_cap = func_ceilings.get(key, DEFAULT_FUNC_LINES_CAP)
            if flen > fn_cap:
                violations.append(
                    f"{rel}:{node.lineno} ({node.name}): function length {flen} > ceiling {fn_cap}"
                )
            ndepth = nesting_depth(node.body)
            n_cap = nesting_ceilings.get(key, DEFAULT_NESTING_CAP)
            if ndepth > n_cap:
                violations.append(
                    f"{rel}:{node.lineno} ({node.name}): nesting depth {ndepth} > ceiling {n_cap}"
                )
        elif isinstance(node, ast.Call):
            qname = _call_qualname(node)
            if qname in (
                "subprocess.run",
                "subprocess.call",
                "subprocess.check_call",
                "subprocess.check_output",
                "urlopen",
                "request.urlopen",
                "urllib.request.urlopen",
            ):
                kw_names = {kw.arg for kw in node.keywords if kw.arg}
                has_kwargs = any(kw.arg is None for kw in node.keywords)
                if "timeout" not in kw_names and not has_kwargs:
                    waived, err = _line_waiver(lines, node.lineno, "HX006")
                    if not waived:
                        detail = f" ({err})" if err else ""
                        violations.append(
                            f"{rel}:{node.lineno}: HX006 {qname} without timeout={detail}"
                        )
            elif qname == "bool" and len(node.args) == 1 and _is_env_get_call(node.args[0]):
                waived, err = _line_waiver(lines, node.lineno, "HX010")
                if not waived:
                    detail = f" ({err})" if err else ""
                    violations.append(
                        f"{rel}:{node.lineno}: HX010 bool() on env string is always True for 'false'/'0'{detail}"
                    )
    return violations


def _check_test_file(
    rel: str,
    lines: list[str],
    tree: ast.AST,
    legacy_sleep_ceilings: Mapping[str, int],
) -> list[str]:
    violations: list[str] = []
    unwaived_sleeps: list[tuple[int, float, str | None]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        qname = _call_qualname(node)
        if qname not in ("time.sleep", "sleep") or not node.args:
            continue
        arg0 = node.args[0]
        if isinstance(arg0, ast.Constant) and isinstance(arg0.value, (int, float)):
            secs = float(arg0.value)
            if secs >= 0.5:
                waived, err = _line_waiver(lines, node.lineno, "HX013")
                if not waived:
                    unwaived_sleeps.append((node.lineno, secs, err))

    allowed_legacy = legacy_sleep_ceilings.get(rel, 0)
    if len(unwaived_sleeps) > allowed_legacy:
        for lineno, secs, err in unwaived_sleeps[allowed_legacy:]:
            detail = f" ({err})" if err else ""
            violations.append(
                f"{rel}:{lineno}: HX013 unwaived wall-clock time.sleep({secs}) in test{detail}"
            )
    return violations


def _semicolon_lines(src: str) -> list[int]:
    """Return sorted 1-based lines holding a `;` OP token (strings/comments ignored)."""
    rows: set[int] = set()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type == tokenize.OP and tok.string == ";":
                rows.add(tok.start[0])
    except (IndentationError, SyntaxError, tokenize.TokenError):
        # A file the tokenizer cannot finish already surfaces via ast.parse.
        pass
    return sorted(rows)


def _check_hx014(
    rel: str,
    src: str,
    lines: list[str],
    legacy_semicolon_ceilings: Mapping[str, int],
) -> list[str]:
    """Flag semicolon-packed lines above a file's frozen legacy ceiling."""
    unwaived: list[tuple[int, str | None]] = []
    for lineno in _semicolon_lines(src):
        waived, err = _line_waiver(lines, lineno, "HX014")
        if not waived:
            unwaived.append((lineno, err))

    allowed_legacy = legacy_semicolon_ceilings.get(rel, 0)
    violations: list[str] = []
    for lineno, err in unwaived[allowed_legacy:]:
        detail = f" ({err})" if err else ""
        violations.append(
            f"{rel}:{lineno}: HX014 semicolon-packed statement(s) on one line{detail}"
        )
    return violations


def check_tree(
    root: str | Path,
    *,
    file_line_ceilings: Mapping[str, int] | None = None,
    func_line_ceilings: Mapping[str, int] | None = None,
    func_nesting_ceilings: Mapping[str, int] | None = None,
    hx013_legacy_ceilings: Mapping[str, int] | None = None,
    hx014_legacy_semicolon_ceilings: Mapping[str, int] | None = None,
) -> dict:
    """Scan `root` (`harness/`, `tower/`, `tests/`) and return `{ok, violations}`."""
    root_path = Path(root)
    f_ceil = dict(FILE_LINE_CEILINGS)
    if file_line_ceilings:
        f_ceil.update(file_line_ceilings)
    fn_ceil = dict(FUNC_LINE_CEILINGS)
    if func_line_ceilings:
        fn_ceil.update(func_line_ceilings)
    nest_ceil = dict(FUNC_NESTING_CEILINGS)
    if func_nesting_ceilings:
        nest_ceil.update(func_nesting_ceilings)
    sleep_ceil = (
        dict(HX013_LEGACY_CEILINGS)
        if hx013_legacy_ceilings is None
        else dict(hx013_legacy_ceilings)
    )
    semicolon_ceil = (
        dict(HX014_LEGACY_SEMICOLON_CEILINGS)
        if hx014_legacy_semicolon_ceilings is None
        else dict(hx014_legacy_semicolon_ceilings)
    )

    violations: list[str] = []
    for subdir in ("harness", "tower"):
        pkg = root_path / subdir
        if not pkg.is_dir():
            continue
        for path in sorted(pkg.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rel = path.relative_to(root_path).as_posix()
            src = path.read_text(encoding="utf-8", errors="replace")
            lines = src.splitlines()
            try:
                tree = ast.parse(src, filename=rel)
            except SyntaxError as exc:
                violations.append(f"{rel}:{exc.lineno}: SyntaxError: {exc.msg}")
                continue
            violations.extend(
                _check_prod_file(rel, lines, tree, f_ceil, fn_ceil, nest_ceil)
            )
            violations.extend(_check_hx014(rel, src, lines, semicolon_ceil))

    tests_dir = root_path / "tests"
    if tests_dir.is_dir():
        for path in sorted(tests_dir.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            rel = path.relative_to(root_path).as_posix()
            src = path.read_text(encoding="utf-8", errors="replace")
            lines = src.splitlines()
            try:
                tree = ast.parse(src, filename=rel)
            except SyntaxError:
                continue
            violations.extend(_check_test_file(rel, lines, tree, sleep_ceil))

    return {"ok": len(violations) == 0, "violations": violations}
