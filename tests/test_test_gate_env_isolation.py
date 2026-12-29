"""Acceptance tests for test_gate subprocess environment isolation.

When packaging/test_gate.py runs from a live body (e.g. during a Mind release),
the parent process inherits the operator's .env (AEDELGARD_ROLLOVER_MAX_TOKENS,
AEDELGARD_SPILL_THRESHOLD, AEDELGARD_DATA_DIR, etc.). The test suite must run
against clean defaults, identical to CI, rather than live-body overrides.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent


def _load_gate():
    spec = importlib.util.spec_from_file_location(
        "test_gate_env_iso_mod", ROOT / "packaging" / "test_gate.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_clean_test_env_strips_aedelgard_vars_and_keeps_system_vars():
    mod = _load_gate()
    base = {
        "PATH": "/usr/bin:/bin",
        "PYTHONUTF8": "1",
        "HOME": "/home/operator",
        "AEDELGARD_ROLLOVER_MAX_TOKENS": "80000",
        "AEDELGARD_SPILL_THRESHOLD": "12000",
        "AEDELGARD_DATA_DIR": "/tmp/live-body",
        "aedelgard_lower_var": "leak",
    }
    cleaned = mod._clean_test_env(base)
    assert cleaned["PATH"] == "/usr/bin:/bin"
    assert cleaned["PYTHONUTF8"] == "1"
    assert cleaned["HOME"] == "/home/operator"
    assert not any(k.upper().startswith("AEDELGARD_") for k in cleaned), cleaned
    # Caller's mapping is never mutated.
    assert base["AEDELGARD_ROLLOVER_MAX_TOKENS"] == "80000"


def test_run_pytest_pass_passes_scrubbed_env_and_keeps_worker_count(monkeypatch):
    mod = _load_gate()
    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["env"] = kwargs.get("env")
        return SimpleNamespace(returncode=0, stdout="1 passed in 0.10s\n", stderr="")

    monkeypatch.setenv("AEDELGARD_ROLLOVER_MAX_TOKENS", "80000")
    monkeypatch.setenv("AEDELGARD_SPILL_THRESHOLD", "4000")
    monkeypatch.setenv("AEDELGARD_TEST_WORKERS", "2")
    monkeypatch.setattr(mod.subprocess, "run", fake_run)

    failures, summary = mod._run_pytest_pass(["tests/test_rollover.py"], parallel=True)
    assert failures == set()
    assert "1 passed" in summary
    # Worker count is read from parent env before spawning pytest.
    assert "-n" in captured["cmd"]
    idx = captured["cmd"].index("-n")
    assert captured["cmd"][idx + 1] == "2"
    # Child pytest receives a scrubbed env with no AEDELGARD_* overrides.
    env = captured["env"]
    assert isinstance(env, dict), "subprocess.run must receive an explicit env dict"
    assert not any(k.upper().startswith("AEDELGARD_") for k in env), env


def test_rollover_tests_pass_under_test_gate_even_with_live_rollover_env(monkeypatch):
    """Real subprocess proof: live AEDELGARD_ROLLOVER_MAX_TOKENS=80000 in the
    parent process must not poison the two rollover tests when run via
    test_gate._run_pytest_pass."""
    mod = _load_gate()
    monkeypatch.setenv("AEDELGARD_ROLLOVER_MAX_TOKENS", "80000")
    monkeypatch.setenv("AEDELGARD_SPILL_THRESHOLD", "4000")

    targets = [
        "tests/test_rollover.py::test_should_roll_needs_both_cold_cache_and_size",
        "tests/test_prompt_economy_cuts.py::test_rollover_warm_cache_hard_cap_triggers_above_max_tokens",
    ]
    failures, summary = mod._run_pytest_pass(targets, parallel=False)
    assert failures == set(), f"unexpected failures: {failures} ({summary})"
    assert "2 passed" in summary, summary
