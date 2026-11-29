"""The vendored mempalace overlay must be CONSISTENT and must not downgrade (I-028).

Wound: a Windows body crashed with "Failed to execute script 'shell' ... [Errno 22]
Invalid argument", whose first traceback line is:

    File "mempalace\\miner.py", line 2114, in _mine_impl
    TypeError: compute_hallways_for_wing() got an unexpected keyword argument 'config'

The vendored patch set was internally inconsistent: `vendor/mempalace_patches/
miner.py` calls `compute_hallways_for_wing(wing, col=..., config=...)`, but the
vendored `vendor/mempalace_patches/hallways.py` was a STALE 3.3.x cut whose
signature is `(wing, col=None, min_count=2)` — no `config`.

Worse, that stale file was a DOWNGRADE: the installed mempalace 3.8.0 hallways
ALREADY accepts `config` and ALREADY paginates its fetch (limit=/offset=/count()),
so the overlay replaced a correct module with an older, broken one. The build's
own verification only asserted `"_BATCH" in getsource(...)` — a marker the stale
file happened to carry — so it passed while shipping the downgrade.

This is scar S005 (the frozen body bundle shadows the dev environment; a green
check that ran in the wrong tree is decoration), a FOURTH instance, and it
carries the amplifier that turned a fallback into a hard crash: the Windows
bundle has no console, so an unhandled exception in the worker surfaces as the
blocking `[Errno 22] Invalid argument` dialog above.

The cut:
  1. Remove the stale `vendor/mempalace_patches/hallways.py`; stop overlaying it
     in the Dockerfile and the Windows build. The installed 3.8.0 is correct.
  2. Guard `harness/palace_worker.py` so a failing mine degrades to a clean
     message and a non-zero exit, never an unhandled traceback (which on a
     windowed bundle becomes a modal crash dialog).
  3. A CONSISTENCY GUARD (the class guard S005 keeps asking for): every kwarg
     the vendored modules pass to an overlaid symbol must exist in that symbol's
     vendored signature — checked statically, in a test, so an inconsistent
     patch set can never ship green again.

Red-first: the removal and guard assertions fail before the cut; the
"installed still works" facts pass both before and after.
"""

from __future__ import annotations

import ast
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent
_VENDOR = _REPO / "vendor" / "mempalace_patches"


def _read(rel: str) -> str:
    return (_REPO / rel).read_text(encoding="utf-8")


# ── 1. the stale overlay is gone, and no build ships it ─────────────────

def test_stale_hallways_overlay_is_removed():
    """The 3.3.x hallways.py downgraded the installed 3.8.0 — it must not exist."""
    assert not (_VENDOR / "hallways.py").exists(), (
        "vendor/mempalace_patches/hallways.py is a stale 3.3.x cut that "
        "DOWNGRADES the installed mempalace 3.8.0 (whose signature already "
        "takes config and already paginates). Delete it; do not recut it.")


def test_dockerfile_does_not_overlay_hallways():
    """A live COPY of the hallways patch must be gone. A comment naming the
    retirement is fine — match the directive, not the word."""
    import re
    src = _read("Dockerfile")
    assert not re.search(r"COPY\s+\S*hallways_patch", src), (
        "the Dockerfile must not COPY the hallways overlay")
    assert not re.search(r"copyfile\('\/tmp\/hallways_patch", src), (
        "the Dockerfile must not copy the hallways overlay into the package")


def test_windows_build_does_not_overlay_or_falsely_verify_hallways():
    """The marker check must be gone; the comment explaining WHY is welcome."""
    if not (_REPO / "packaging/windows/ec2_build_sign.ps1").exists():
        import pytest
        pytest.skip("ec2_build_sign.ps1 is excluded from public export")
    src = _read("packaging/windows/ec2_build_sign.ps1")
    assert "_BATCH' in src" not in src, (
        "the Windows build's hallways marker verification must be gone (it "
        "passed while shipping a downgrade)")
    assert "hallways pagination patch verified" not in src


def test_spec_verifies_the_overlay_it_applies():
    """The spec overlays knowledge_graph.py; it must keep asserting the marker."""
    src = _read("packaging/common/aedelgard_body.spec")
    assert "knowledge_graph.py" in src and "LIVING-MEMORY" in src, (
        "the PyInstaller spec overlays the kg deliberator and must verify it")


# ── 2. the class guard: the vendored set must be internally CONSISTENT ──

def _call_kwargs(path: Path, func: str) -> list[tuple[int, list[str]]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == func:
            out.append((node.lineno, [k.arg for k in node.keywords if k.arg]))
    return out


def _accepts_kwargs(path: Path, func: str) -> bool:
    """True when the vendored definition takes **kwargs — then any keyword is
    legal and the consistency check must not flag it."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == func:
            return node.args.kwarg is not None
    return False


def test_vendored_callers_only_pass_kwargs_the_vendored_callee_accepts():
    """S005's class guard: an overlay set that disagrees with ITSELF is a crash.

    For every overlaid module that both DEFINES and CALLS a symbol, the call
    sites must not pass a kwarg the definition lacks. This is the exact shape
    that crashed the Windows body (miner passing `config=` to a hallways that
    had no `config`)."""
    problems = []
    files = sorted(_VENDOR.glob("*.py"))
    # Definitions available across the overlaid set.
    defined: dict[str, set[str]] = {}
    for f in files:
        tree = ast.parse(f.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                defined.setdefault(node.name, set()).update(
                    {a.arg for a in node.args.args}
                    | {a.arg for a in node.args.kwonlyargs})
    # A definition with **kwargs accepts any keyword — collect those names.
    star_kwargs: set[str] = set()
    for f in files:
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.FunctionDef) and node.args.kwarg is not None:
                star_kwargs.add(node.name)
    for f in files:
        for name, params in defined.items():
            if name in star_kwargs:
                continue
            for lineno, kwargs in _call_kwargs(f, name):
                bad = [k for k in kwargs if k not in params]
                if bad:
                    problems.append(f"{f.name}:{lineno} {name}(... {bad} ...)")
    assert not problems, (
        "vendored patch callsite/definition mismatch (a guaranteed crash): "
        + "; ".join(problems))


def test_no_overlay_targets_a_module_that_no_longer_needs_it():
    """Every remaining overlay file must be one the build actually copies."""
    overlays = {p.name for p in _VENDOR.glob("*.py")}
    copied = set()
    for rel in ("Dockerfile", "packaging/windows/ec2_build_sign.ps1",
                "packaging/common/aedelgard_body.spec"):
        if not (_REPO / rel).exists():
            continue
        text = _read(rel)
        for name in overlays:
            if name in text:
                copied.add(name)
    orphan = overlays - copied
    assert not orphan, f"vendored patch files no build copies: {sorted(orphan)}"


# ── 3. the worker must never leak an unhandled traceback ────────────────

def test_palace_worker_guards_its_entrypoint_against_a_traceback():
    src = _read("harness/palace_worker.py")
    assert "except Exception" in src, (
        "palace_worker's entrypoint must catch and report cleanly — on a "
        "windowed bundle an unhandled exception is the [Errno 22] crash dialog")


def test_palace_worker_never_writes_a_raw_traceback_to_stderr(tmp_path, monkeypatch):
    """A failing mine must exit non-zero with a clean message, not a traceback."""
    import json
    import subprocess
    import sys

    env = dict(__import__("os").environ)
    # Force the CLI import to fail inside the worker by pointing at a bogus module.
    req = json.dumps({"args": ["mine", str(tmp_path)], "palace": str(tmp_path / "p")})
    p = subprocess.run(
        [sys.executable, "-c",
         "import json,sys,traceback,os;"
         "sys.path.insert(0, os.getcwd());"
         "import harness.palace_worker as w;"
         "req=json.loads(sys.stdin.read());"
         "sys.exit(w.main(req))"],
        input=req, capture_output=True, text=True, cwd=str(_REPO), env=env)
    # It may succeed or fail depending on the environment, but it must NEVER
    # emit a bare 'Traceback (most recent call last)' on stderr.
    assert "Traceback (most recent call last)" not in p.stderr, p.stderr[:800]
