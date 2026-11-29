"""Tests for Hermes Steal #6: The Code-Health Ratchet (harness/code_health.py).

Enforces:
1. Per-file line ceilings, per-function line ceilings, and per-function nesting
   depth ceilings across harness/ and tower/ — new code must stay under the
   default caps (1500 file lines, 200 function lines, 6 nesting depth), while
   pre-existing oversized units are locked at their baseline ceiling so they
   can only shrink, never grow.
2. AST hygiene rules:
   - HX006: subprocess.run/call/check_call/check_output and urlopen in
     harness/ or tower/ must pass an explicit timeout= keyword (or **kwargs),
     unless waived with `# health: allow HX006 -- <why>`.
   - HX010: bool(os.getenv(...)) / bool(os.environ.get(...)) is banned in
     harness/ and tower/ because bool("false") is True.
   - HX013: wall-clock time.sleep(>= 0.5) in tests/ (outside the frozen legacy
     allowlist) is banned unless waived with `# health: allow HX013 -- <why>`.
3. Waiver discipline: bare `# noqa` does NOT waive a code-health rule, and
   `# health: allow <RULE>` without `-- <non-empty reason>` is flagged as an
   invalid waiver.
"""
from __future__ import annotations

import textwrap
from pathlib import Path

from harness import code_health

ROOT = Path(__file__).resolve().parent.parent


def test_live_repository_passes_code_health_ratchet():
    """The entire live harness/, tower/, and tests/ tree must pass with zero violations."""
    report = code_health.check_tree(ROOT)
    assert report["ok"] is True, "Code-health violations:\n" + "\n".join(report["violations"])
    assert report["violations"] == []


def test_hx006_catches_subprocess_and_urlopen_without_timeout(tmp_path):
    pkg = tmp_path / "harness"
    pkg.mkdir()
    bad = pkg / "sample.py"
    bad.write_text(
        textwrap.dedent(
            """\
            import subprocess
            import urllib.request

            def run_it():
                subprocess.run(["git", "status"], capture_output=True)
                urllib.request.urlopen("https://example.com/status")
            """
        ),
        encoding="utf-8",
    )
    report = code_health.check_tree(tmp_path)
    assert report["ok"] is False
    msgs = "\n".join(report["violations"])
    assert "HX006" in msgs
    assert "sample.py:5" in msgs
    assert "sample.py:6" in msgs


def test_hx006_allows_explicit_timeout_or_kwargs_or_valid_waiver(tmp_path):
    pkg = tmp_path / "harness"
    pkg.mkdir()
    good = pkg / "good.py"
    good.write_text(
        textwrap.dedent(
            """\
            import subprocess

            def run_it(**kw):
                subprocess.run(["git", "status"], timeout=10)
                subprocess.run(["git", "status"], **kw)
                subprocess.run(["git", "status"])  # health: allow HX006 -- caller wraps in alarm
            """
        ),
        encoding="utf-8",
    )
    report = code_health.check_tree(tmp_path)
    assert report["ok"] is True, report["violations"]


def test_waiver_without_reason_or_bare_noqa_is_rejected(tmp_path):
    pkg = tmp_path / "harness"
    pkg.mkdir()
    bad = pkg / "waiver.py"
    bad.write_text(
        textwrap.dedent(
            """\
            import subprocess

            def f():
                subprocess.run(["echo", "1"])  # noqa
                subprocess.run(["echo", "2"])  # health: allow HX006
                subprocess.run(["echo", "3"])  # health: allow HX006 --
            """
        ),
        encoding="utf-8",
    )
    report = code_health.check_tree(tmp_path)
    assert report["ok"] is False
    assert len(report["violations"]) == 3


def test_hx010_catches_bool_on_getenv_and_environ_get(tmp_path):
    pkg = tmp_path / "harness"
    pkg.mkdir()
    bad = pkg / "env_bug.py"
    bad.write_text(
        textwrap.dedent(
            """\
            import os

            flag1 = bool(os.getenv("FEATURE_X"))
            flag2 = bool(os.environ.get("FEATURE_Y", "false"))
            """
        ),
        encoding="utf-8",
    )
    report = code_health.check_tree(tmp_path)
    assert report["ok"] is False
    msgs = "\n".join(report["violations"])
    assert "HX010" in msgs
    assert "env_bug.py:3" in msgs
    assert "env_bug.py:4" in msgs


def test_hx013_catches_unwaived_wall_clock_sleep_in_tests(tmp_path):
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    bad_test = tests_dir / "test_slow.py"
    bad_test.write_text(
        textwrap.dedent(
            """\
            import time

            def test_bad():
                time.sleep(0.01)  # tiny yield under 0.5s is fine
                time.sleep(1.0)   # unwaived wall-clock sleep >= 0.5s fails HX013
                time.sleep(2.0)   # health: allow HX013 -- testing real 2s debounce window
            """
        ),
        encoding="utf-8",
    )
    report = code_health.check_tree(tmp_path)
    assert report["ok"] is False
    assert len(report["violations"]) == 1
    assert "HX013" in report["violations"][0]
    assert "test_slow.py:5" in report["violations"][0]


def test_ratchet_enforces_file_function_and_nesting_ceilings(tmp_path):
    pkg = tmp_path / "harness"
    pkg.mkdir()
    deep = pkg / "deep.py"
    deep.write_text(
        textwrap.dedent(
            """\
            def too_deep(x):
                if x > 0:
                    if x > 1:
                        if x > 2:
                            if x > 3:
                                if x > 4:
                                    if x > 5:
                                        if x > 6:
                                            return x
                return 0
            """
        ),
        encoding="utf-8",
    )
    report = code_health.check_tree(tmp_path)
    assert report["ok"] is False
    assert any("nesting depth 7 > ceiling 6" in v for v in report["violations"])

    # If a baseline ceiling is provided for that function at 7, it passes at 7 but fails at 8.
    report_at_ceiling = code_health.check_tree(
        tmp_path, func_nesting_ceilings={"harness/deep.py:too_deep": 7}
    )
    assert report_at_ceiling["ok"] is True

    report_over_ceiling = code_health.check_tree(
        tmp_path, func_nesting_ceilings={"harness/deep.py:too_deep": 6}
    )
    assert report_over_ceiling["ok"] is False
