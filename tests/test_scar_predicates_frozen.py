"""A ``{python}`` scar check must really run on a packaged body.

2026-12-28 (Galadriel, v1.30.20-mind AppImage): ``{python}`` expanded to
sys.executable, which on a frozen body is the body itself. S007's check booted
a second body, which exited 0, and a made-up commit id went through twice.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from harness import check_runner
from harness import scar_predicates as sp

pytestmark = pytest.mark.skipif(os.name == "nt", reason="fake bodies are shebang scripts")

ROOT = Path(__file__).resolve().parents[1]
REAL_PYTHON = sys.executable
FAKE_ID = "deadbeef" * 5

# Behaves like packaging/common/shell.py: --run-mcp runs a script, anything
# else "boots a body", which here means exit 0 without running anything.
FAKE_SHELL = f"""#!{REAL_PYTHON}
import os, runpy, sys
if len(sys.argv) >= 4 and sys.argv[1] == "--run-mcp":
    sys.path.insert(0, sys.argv[2])
    sys.argv = [sys.argv[3]]
    runpy.run_path(sys.argv[0], run_name="__main__")
    sys.exit(0)
sys.exit(0)
"""
OLD_BODY = f"#!{REAL_PYTHON}\nimport sys; sys.exit(0)\n"


def _exe(path: Path, text: str) -> str:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)
    return str(path)


def _git(repo, *args) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo, capture_output=True, text=True, timeout=30, check=True).stdout.strip()


def _configure(data_root: Path, **row) -> None:
    cfg = data_root / "config"
    cfg.mkdir(exist_ok=True)
    row = {"scar_id": "S007", "name": "ids are real",
           "command_regex": r"\bgit\s+commit\b", "timeout_s": 30, **row}
    (cfg / "scar_predicates.json").write_text(json.dumps({"predicates": [row]}), encoding="utf-8")


@pytest.fixture
def frozen(monkeypatch, tmp_path):
    """Pretend to be a packaged body whose sys.executable is `exe`."""
    def _freeze(exe: str, run_mcp: bool = True):
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", exe)
        if run_mcp:
            monkeypatch.setenv("AEDELGARD_SHELL_RUN_MCP", "1")
        else:
            monkeypatch.delenv("AEDELGARD_SHELL_RUN_MCP", raising=False)
    return _freeze


def _leftover_proofs(tmp_dir: Path) -> list:
    return list(tmp_dir.glob("scar-check-*.proof"))


def test_s007_check_blocks_a_made_up_id_and_passes_a_real_one_on_a_frozen_body(
        tmp_path, frozen, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "first")
    real = _git(repo, "rev-parse", "HEAD")
    _configure(tmp_path, pass_command=True,
               check_cmd=["{python}", "-I", "{harness}/sha_check.py"])
    frozen(_exe(tmp_path / "aedelgard-body", FAKE_SHELL))

    res = sp.evaluate(f"git commit -m 'probe {FAKE_ID}'", data_root=tmp_path, working_dir=repo)
    assert res is not None and res.passed is False and res.returncode == 1
    assert "deadbeefdead" in res.reason

    assert sp.evaluate(f"git commit -m 'probe {real}'", data_root=tmp_path, working_dir=repo) is None
    assert _leftover_proofs(tmp_path) == []


def test_dash_c_check_keeps_its_exit_code_on_a_frozen_body(tmp_path, frozen):
    _configure(tmp_path, check_cmd=["{python}", "-c", "import sys; sys.exit(3)"])
    frozen(_exe(tmp_path / "aedelgard-body", FAKE_SHELL))
    res = sp.evaluate("git commit -m x", data_root=tmp_path)
    assert res is not None and res.returncode == 3


@pytest.mark.parametrize("on_error, blocked", [("allow", False), ("deny", True)])
def test_exit_zero_from_a_check_that_never_ran_is_not_a_pass(tmp_path, frozen, on_error, blocked):
    """A body that ignores --run-mcp and exits 0 is exactly the 2026-12-28 bug."""
    _configure(tmp_path, on_error=on_error, check_cmd=["{python}", "-c", "import sys; sys.exit(1)"])
    frozen(_exe(tmp_path / "aedelgard-body", OLD_BODY))
    res = sp.evaluate("git commit -m x", data_root=tmp_path)
    if blocked:
        assert res is not None and res.returncode is None
        assert "never ran" in res.reason
    else:
        assert res is None


def test_a_shell_without_run_mcp_cannot_run_python_checks(tmp_path, frozen):
    _configure(tmp_path, on_error="deny", check_cmd=["{python}", "-c", "pass"])
    frozen(_exe(tmp_path / "aedelgard-body", FAKE_SHELL), run_mcp=False)
    res = sp.evaluate("git commit -m x", data_root=tmp_path)
    assert res is not None and "could not be executed" in res.reason


def test_a_check_with_its_own_interpreter_is_left_alone_on_a_frozen_body(tmp_path, frozen):
    _configure(tmp_path, check_cmd=[REAL_PYTHON, "-c", "import sys; sys.exit(5)"])
    frozen(_exe(tmp_path / "aedelgard-body", OLD_BODY))
    res = sp.evaluate("git commit -m x", data_root=tmp_path)
    assert res is not None and res.returncode == 5


def test_runner_refuses_a_line_it_does_not_understand(monkeypatch):
    monkeypatch.setenv(check_runner.ARGV_ENV, json.dumps(["-I", "-W", "ignore"]))
    monkeypatch.delenv(check_runner.PROOF_ENV, raising=False)
    assert check_runner.main() == 2
