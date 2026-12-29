"""test_gate.py - THE RATCHET (2026-09-30): no release may add a failing test.

Before this, packaging/release.py routed builds (down to the ~$900 eSigner
route) without ever running the suite, and neither release workflow ran
pytest. A red main could not stop a release.

The gate runs the suite and compares its failures with a committed per-platform
baseline, tests/known_failures/<platform>.txt:
  * a failure NOT in the baseline  -> REFUSED (exit 1), listed by name;
  * a baseline entry that now passes -> reported as FIXED, so the list can
    shrink (re-baseline to lock the gain in);
  * no baseline for this platform   -> REFUSED, with the one command that
    creates it. A missing baseline is never read as "all clear".
The baseline is only rewritten by an explicit --update-baseline, which prints
what it wrote. Commit that file: the ratchet is audible in git history.

Usage:
    python packaging/test_gate.py                    # gate (exit 0 / 1)
    python packaging/test_gate.py --update-baseline  # record current failures
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from collections.abc import Mapping
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BASELINE_DIR = REPO_ROOT / "tests" / "known_failures"
_LINE = re.compile(r"^(FAILED|ERROR) (.+?)(?: - .*)?$")


def platform_key() -> str:
    return {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")


def baseline_path(key: str | None = None) -> Path:
    return BASELINE_DIR / f"{key or platform_key()}.txt"


def parse_failures(pytest_output: str) -> set[str]:
    """Node ids from pytest's -rfE short summary ('FAILED id - msg', 'ERROR id')."""
    out = set()
    for line in pytest_output.splitlines():
        m = _LINE.match(line.strip())
        if m:
            out.add(m.group(2).strip())
    return out


def read_baseline(path: Path) -> set[str] | None:
    if not path.exists():
        return None
    return {l.strip() for l in path.read_text(encoding="utf-8").splitlines()
            if l.strip() and not l.lstrip().startswith("#")}


def compare(current: set[str], baseline: set[str]) -> tuple[list[str], list[str]]:
    """(new failures, fixed baseline entries), both sorted."""
    return sorted(current - baseline), sorted(baseline - current)


_BROWSER_MARKER_RE = re.compile(
    r"(?<!\w)(?:sync_playwright|async_playwright|_tower_page|_fidelity|_palace|open_page|chromium\.launch)(?!\w)"
)


def _is_browser_test(path: Path) -> bool:
    name = path.name
    if name.endswith("_browser.py") or name == "test_livery_render.py":
        return True
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return bool(_BROWSER_MARKER_RE.search(text))


def split_test_files(tests_dir: Path) -> tuple[list[Path], list[Path]]:
    """Partition test_*.py into disjoint (unit_files, browser_files)."""
    unit_files: list[Path] = []
    browser_files: list[Path] = []
    for path in sorted(tests_dir.glob("test_*.py")):
        if _is_browser_test(path):
            browser_files.append(path)
        else:
            unit_files.append(path)
    return unit_files, browser_files


# The onboarding browser test walks a user's first-run flow, which is
# only meaningful against the state it sets up itself. It is split out of the
# shared browser list and run in its OWN fresh, serial pytest process, exactly
# once; the other browser tests keep their own group (skipped when empty).
_OWN_PROCESS_BROWSER = ("test_local_onboarding_browser.py",)


def _has_xdist(exe: str) -> bool:
    try:
        r = subprocess.run([exe, "-c", "import xdist"], capture_output=True, timeout=10)
        return r.returncode == 0
    except Exception:
        return False


def _extract_summary(out: str) -> str:
    return next(
        (l.strip() for l in reversed(out.splitlines())
         if re.search(r"\b(passed|failed|error)s?\b.* in ", l)),
        "(no summary)",
    )


def _clean_test_env(base_env: Mapping[str, str] | None = None) -> dict[str, str]:
    """A copy of the environment with every inherited AEDELGARD_* key removed.

    When the gate runs from a live body it inherits the operator's .env
    (AEDELGARD_ROLLOVER_MAX_TOKENS, AEDELGARD_SPILL_THRESHOLD,
    AEDELGARD_DATA_DIR, ...). The suite must see the same clean defaults CI
    sees, so the child pytest process gets a scrubbed env instead of live
    overrides. Neither `os.environ` nor `base_env` is mutated.

    AEDELGARD_TEST_WORKERS is read from os.environ *before* the child is
    spawned (it decides `-n`), so stripping it here keeps that decision intact
    without leaking it into the child.
    """
    source = os.environ if base_env is None else base_env
    return {k: v for k, v in source.items()
            if not k.upper().startswith("AEDELGARD_")}


def _run_pytest_pass(targets: list[str], *, parallel: bool) -> tuple[set[str], str]:
    cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
           "-rfE", "--continue-on-collection-errors"]
    actions = os.environ.get("GITHUB_ACTIONS") == "true"
    if actions:
        cmd.extend(["--tb=short", "--show-capture=no", "--no-showlocals", "--disable-warnings"])
    if parallel:
        workers = os.environ.get("AEDELGARD_TEST_WORKERS", "auto").strip() or "auto"
        cmd.extend(["-n", workers, "--dist", "worksteal"])
    cmd.extend(targets)
    r = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=_clean_test_env())
    if actions and r.returncode:
        # A rerun can pass. Keep the first failure out of the machine-readable gate stream.
        print("Original pytest failure (exit %d):" % r.returncode, file=sys.stderr)
        for line in r.stdout[:64000].splitlines():
            print("pytest |", line, file=sys.stderr)
        if len(r.stdout) > 64000:
            print("pytest | [diagnostics truncated]", file=sys.stderr)
    out = r.stdout + r.stderr
    return parse_failures(out), _extract_summary(out)


def _merge_summaries(summaries: list[str], elapsed_s: float) -> str:
    totals = {"failed": 0, "passed": 0, "skipped": 0, "errors": 0}
    parsed_secs = 0.0
    for s in summaries:
        for key, pat in (
            ("failed", r"(\d+)\s+failed"),
            ("passed", r"(\d+)\s+passed"),
            ("skipped", r"(\d+)\s+skipped"),
            ("errors", r"(\d+)\s+errors?"),
        ):
            m = re.search(pat, s)
            if m:
                totals[key] += int(m.group(1))
        ms = re.search(r"\bin\s+([\d.]+)s", s)
        if ms:
            parsed_secs += float(ms.group(1))
    parts = []
    if totals["failed"]:
        parts.append(f"{totals['failed']} failed")
    if totals["passed"] or not parts:
        parts.append(f"{totals['passed']} passed")
    if totals["skipped"]:
        parts.append(f"{totals['skipped']} skipped")
    if totals["errors"]:
        label = "error" if totals["errors"] == 1 else "errors"
        parts.append(f"{totals['errors']} {label}")
    secs = parsed_secs if parsed_secs > 0 else elapsed_s
    return ", ".join(parts) + f" in {secs:.2f}s"


def run_suite() -> tuple[set[str], str]:
    tests_dir = REPO_ROOT / "tests"
    if not tests_dir.is_dir():
        return _run_pytest_pass(["tests"], parallel=False)

    unit_files, browser_files = split_test_files(tests_dir)
    if not unit_files and not browser_files:
        return _run_pytest_pass(["tests"], parallel=False)

    t0 = time.monotonic()
    failures: set[str] = set()
    summaries: list[str] = []

    if unit_files:
        rel_unit = [str(f.relative_to(REPO_ROOT)) for f in unit_files]
        uf, us = _run_pytest_pass(rel_unit, parallel=_has_xdist(sys.executable))
        failures |= uf
        if us == "(no summary)":
            return failures, "(no summary)"
        summaries.append(us)

    fresh = [f for f in browser_files if f.name in _OWN_PROCESS_BROWSER]
    shared = [f for f in browser_files if f.name not in _OWN_PROCESS_BROWSER]
    browser_groups: list[list[str]] = []
    if shared:
        browser_groups.append([str(f.relative_to(REPO_ROOT)) for f in shared])
    browser_groups += [[str(f.relative_to(REPO_ROOT))] for f in fresh]

    for group in browser_groups:
        bf, bs = _run_pytest_pass(group, parallel=False)
        failures |= bf
        if bs == "(no summary)":
            return failures, "(no summary)"
        summaries.append(bs)

    return failures, _merge_summaries(summaries, time.monotonic() - t0)


def write_baseline(path: Path, failures: set[str], summary: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    head = [f"# Known failures on {platform_key()} -- written by packaging/test_gate.py --update-baseline.",
            f"# Suite at write time: {summary}",
            "# This list may only SHRINK. A new failure refuses the release."]
    path.write_text("\n".join(head + sorted(failures)) + "\n", encoding="utf-8", newline="\n")


def dirty_paths() -> list[str]:
    """Tracked changes AND untracked files: anything that makes the working
    tree differ from HEAD. 2026-10-02 (Galadriel's letter 14): twice in two
    days a gate blessed a tree that was not what got committed (fd03198 went
    out with two EMPTY files that were full on disk). Gate the commit, not
    the working tree: S001, verify the shape at the destination."""
    r = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"],
                       cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        return ["(git status failed: " + (r.stderr.strip() or "unknown") + ")"]
    return [ln[3:] for ln in r.stdout.splitlines() if ln.strip()]


def gate(allow_dirty: bool = False) -> int:
    dirty = dirty_paths()
    if dirty and not allow_dirty:
        print(f"TEST GATE: REFUSED - the working tree differs from HEAD ({len(dirty)} path(s)); "
              "the gate verdict must be about a commit:")
        for p in dirty[:20]:
            print(f"  {p}")
        print("  Commit or remove them, or run in a clean worktree of the commit "
              "(git worktree add <dir> <ref>). For a dev check only: --allow-dirty.")
        return 1
    if dirty:
        print(f"!!! TEST GATE on a DIRTY tree ({len(dirty)} path(s)): a dev check, NOT a verdict on any commit. !!!")
    path = baseline_path()
    baseline = read_baseline(path)
    if baseline is None:
        print(f"TEST GATE: REFUSED - no baseline for {platform_key()} ({path.relative_to(REPO_ROOT)}).")
        print("  Create it once, review it, commit it:  python packaging/test_gate.py --update-baseline")
        return 1
    current, summary = run_suite()
    if summary == "(no summary)":
        print("TEST GATE: REFUSED - the suite did not run (no pytest summary). "
              "Run the gate with an interpreter that has pytest.")
        print(f"TEST GATE ({platform_key()}): {summary}")
        return 1
    new, fixed = compare(current, baseline)
    print(f"TEST GATE ({platform_key()}): {summary}")
    for t in fixed:
        print(f"  FIXED (drop from baseline): {t}")
    if new:
        print(f"TEST GATE: REFUSED - {len(new)} failure(s) not in the baseline:")
        for t in new:
            print(f"  NEW: {t}")
        return 1
    print(f"TEST GATE: PASS - no new failures ({len(current)} known, {len(fixed)} fixed).")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="No release may add a failing test.")
    ap.add_argument("--update-baseline", action="store_true",
                    help="record the current failures as this platform's baseline")
    ap.add_argument("--allow-dirty", action="store_true",
                    help="dev check on an uncommitted tree; never a release verdict")
    args = ap.parse_args(argv)
    if args.update_baseline:
        current, summary = run_suite()
        path = baseline_path()
        old = read_baseline(path) or set()
        write_baseline(path, current, summary)
        print(f"BASELINE WRITTEN: {path.relative_to(REPO_ROOT)} ({len(current)} entries; suite: {summary})")
        for t in sorted(current - old):
            print(f"  + {t}")
        for t in sorted(old - current):
            print(f"  - {t}")
        return 0
    return gate(allow_dirty=args.allow_dirty)


if __name__ == "__main__":
    sys.exit(main())
