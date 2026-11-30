"""Acceptance tests — E1 Machine-Enforced Scar Predicates (harness/scar_predicates.py).

Verifies the deterministic local predicate engine that backs earned scars
with check commands configured in ``<data_root>/config/scar_predicates.json``.
Pure local execution: no network, no LLM calls, no shell=True.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _write_cfg(data_root: Path, predicates: list[dict]) -> Path:
    cfg = data_root / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    path = cfg / "scar_predicates.json"
    path.write_text(json.dumps({"predicates": predicates}), encoding="utf-8")
    return path


def test_missing_or_empty_config_returns_none(tmp_path):
    from harness import scar_predicates as sp

    assert sp.load_predicates(tmp_path) == []
    assert sp.evaluate("git commit -m 'hi'", data_root=tmp_path) is None


def test_corrupt_json_fails_open_without_raising(tmp_path):
    from harness import scar_predicates as sp

    cfg = tmp_path / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / "scar_predicates.json").write_text("{not valid json", encoding="utf-8")
    assert sp.load_predicates(tmp_path) == []
    assert sp.evaluate("git commit -m 'hi'", data_root=tmp_path) is None


def test_matching_predicate_pass_returns_none(tmp_path):
    from harness import scar_predicates as sp

    repo = tmp_path / "sample-repo"
    repo.mkdir()
    _write_cfg(tmp_path, [{
        "scar_id": "S004",
        "name": "pass-check",
        "command_regex": r"\bgit\s+(commit|push)\b",
        "path_contains": ["sample-repo"],
        "check_cmd": ["{python}", "-c", "import sys; sys.exit(0)"],
        "timeout_s": 5.0,
    }])

    res = sp.evaluate("git commit -m 'ok'", data_root=tmp_path, working_dir=str(repo))
    assert res is None


def test_matching_predicate_failure_returns_failed_result_with_redacted_reason(tmp_path):
    from harness import scar_predicates as sp

    repo = tmp_path / "sample-repo"
    repo.mkdir()
    _write_cfg(tmp_path, [{
        "scar_id": "S004",
        "name": "private-names-check",
        "command_regex": r"\bgit\s+(commit|push)\b",
        "path_contains": ["sample-repo"],
        "check_cmd": [
            "{python}", "-c",
            "import sys; sys.stderr.write('FAILED leak github_pat_1234567890abcdefghijklmno\\n'); sys.exit(1)",
        ],
        "timeout_s": 5.0,
    }])

    res = sp.evaluate("git commit -m 'test'", data_root=tmp_path, working_dir=str(repo))
    assert res is not None
    assert res.passed is False
    assert res.scar_id == "S004"
    assert res.name == "private-names-check"
    assert res.returncode == 1
    assert "github_pat_1234567890abcdefghijklmno" not in res.reason
    assert "REDACTED" in res.reason or "S004" in res.reason


def test_path_contains_scopes_predicate_and_extracts_git_dash_c(tmp_path):
    from harness import scar_predicates as sp

    target = tmp_path / "public-repo"
    other = tmp_path / "private-notes"
    target.mkdir()
    other.mkdir()
    _write_cfg(tmp_path, [{
        "scar_id": "S004",
        "name": "public-only",
        "command_regex": r"\bgit\s+(commit|push)\b",
        "path_contains": ["public-repo"],
        "check_cmd": ["{python}", "-c", "import sys; sys.exit(2)"],
    }])

    # Unrelated repo does not trigger
    assert sp.evaluate("git commit -m 'ok'", data_root=tmp_path, working_dir=str(other)) is None

    # git -C <target> triggers even when working_dir is None
    res = sp.evaluate(f"git -C {target} push origin main", data_root=tmp_path, working_dir=None)
    assert res is not None
    assert res.passed is False
    assert res.scar_id == "S004"
    assert res.returncode == 2


def test_disabled_predicate_and_env_opt_out_are_skipped(tmp_path, monkeypatch):
    from harness import scar_predicates as sp

    _write_cfg(tmp_path, [
        {
            "scar_id": "S001",
            "name": "disabled-rule",
            "command_regex": r"\bgit\s+commit\b",
            "check_cmd": ["{python}", "-c", "import sys; sys.exit(1)"],
            "enabled": False,
        },
        {
            "scar_id": "S004",
            "name": "active-rule",
            "command_regex": r"\bgit\s+commit\b",
            "check_cmd": ["{python}", "-c", "import sys; sys.exit(1)"],
            "enabled": True,
        },
    ])

    # Active rule fires normally
    res = sp.evaluate("git commit -m 'x'", data_root=tmp_path)
    assert res is not None and res.scar_id == "S004"

    # Opt-out env disables all predicates
    monkeypatch.setenv("AEDELGARD_SCAR_PREDICATES", "0")
    assert sp.evaluate("git commit -m 'x'", data_root=tmp_path) is None


def test_timeout_respects_on_error_allow_and_deny(tmp_path):
    from harness import scar_predicates as sp

    _write_cfg(tmp_path, [{
        "scar_id": "S005",
        "name": "slow-allow",
        "command_regex": r"\bgit\s+push\b",
        "check_cmd": ["{python}", "-c", "import time; time.sleep(3)"],
        "timeout_s": 0.5,
        "on_error": "allow",
    }])
    assert sp.evaluate("git push", data_root=tmp_path) is None

    _write_cfg(tmp_path, [{
        "scar_id": "S005",
        "name": "slow-deny",
        "command_regex": r"\bgit\s+push\b",
        "check_cmd": ["{python}", "-c", "import time; time.sleep(3)"],
        "timeout_s": 0.5,
        "on_error": "deny",
    }])
    res = sp.evaluate("git push", data_root=tmp_path)
    assert res is not None
    assert res.passed is False
    assert res.scar_id == "S005"
    assert res.returncode is None


def test_invalid_regex_in_one_predicate_does_not_block_later_predicates(tmp_path):
    from harness import scar_predicates as sp

    _write_cfg(tmp_path, [
        {
            "scar_id": "S001",
            "name": "bad-regex",
            "command_regex": "[unclosed",
            "check_cmd": ["{python}", "-c", "import sys; sys.exit(1)"],
        },
        {
            "scar_id": "S004",
            "name": "good-regex",
            "command_regex": r"\bgit\s+commit\b",
            "check_cmd": ["{python}", "-c", "import sys; sys.exit(1)"],
        },
    ])
    res = sp.evaluate("git commit -m 'x'", data_root=tmp_path)
    assert res is not None and res.scar_id == "S004"
