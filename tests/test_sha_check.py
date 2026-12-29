"""A predicate may read the command it gates, and a commit id that names
nothing is stopped before it reaches a lasting record.

2026-12-26: a merge body carried a Source-Commit id that no repository holds.
The check could not be written then, because a check never saw the command.
"""
from __future__ import annotations

import json
import subprocess
import sys

import pytest

from harness import scar_predicates as sp

FAKE = "7e8e8919b7f43c1a0d9d0a5e1c76b7d3c2b2f0b8"
# Newlines are compared as text: a Windows text pipe writes them as \r\n.
ECHO = ("import sys; d = sys.stdin.buffer.read().decode('utf-8').replace('\\r\\n', '\\n'); "
        "sys.exit(f'{len(d)}:{d[:80]!a}')")


def _git(repo, *args) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo, capture_output=True, text=True, timeout=30, check=True).stdout.strip()


def _repo(path) -> str:
    path.mkdir()
    _git(path, "init", "-q")
    _git(path, "commit", "-q", "--allow-empty", "-m", path.name)
    return _git(path, "rev-parse", "HEAD")


def _configure(data_root, **row):
    cfg = data_root / "config"
    cfg.mkdir(exist_ok=True)
    row = {"scar_id": "S007", "name": "ids are real", "command_regex": r"\bgh\s+pr\b|\bgit\s+commit\b",
           "timeout_s": 30, **row}
    (cfg / "scar_predicates.json").write_text(json.dumps({"predicates": [row]}), encoding="utf-8")


# ── the command on stdin, for the checks that ask ────────────────────


def test_a_check_that_asks_reads_the_whole_command(tmp_path):
    _configure(tmp_path, pass_command=True, check_cmd=["{python}", "-c", ECHO])
    command = "gh pr merge 57 --body 'före → efter'\nSource-Commit: x"
    res = sp.evaluate(command, data_root=tmp_path)
    assert res is not None and f"{len(command)}:" in res.reason and "Source-Commit" in res.reason


def test_a_command_too_long_for_an_environment_variable_arrives_whole(tmp_path):
    _configure(tmp_path, pass_command=True, check_cmd=["{python}", "-c", ECHO])
    command = "git commit -m '" + "word " * 60_000 + "'"
    res = sp.evaluate(command, data_root=tmp_path)
    assert res is not None and f"{len(command)}:" in res.reason


def test_a_check_that_ignores_a_long_command_still_decides(tmp_path):
    _configure(tmp_path, pass_command=True, check_cmd=["{python}", "-c", "import sys; sys.exit(3)"])
    res = sp.evaluate("git commit -m '" + "word " * 60_000 + "'", data_root=tmp_path)
    assert res is not None and res.returncode == 3


@pytest.mark.parametrize("row", [{}, {"pass_command": False}, {"pass_command": "yes"}])
def test_a_check_that_does_not_ask_is_run_exactly_as_before(tmp_path, monkeypatch, row):
    seen = {}

    def fake_run(argv, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(argv, 0, "", "")

    _configure(tmp_path, check_cmd=["{python}", "-c", "pass"], **row)
    monkeypatch.setattr(sp.subprocess, "run", fake_run)
    assert sp.evaluate("git commit -m x", data_root=tmp_path) is None
    assert set(seen) == {"cwd", "capture_output", "text", "timeout", "check"}


# ── the check for S007 ───────────────────────────────────────────────


@pytest.fixture
def world(tmp_path):
    """The public repo the command runs in, and the private one it cites."""
    here, cited = _repo(tmp_path / "core"), _repo(tmp_path / "body")

    def judge(command, *repos, cwd="core"):
        _configure(tmp_path, pass_command=True, check_cmd=[
            "{python}", "-I", "{harness}/sha_check.py", *(str(tmp_path / r) for r in repos)])
        return sp.evaluate(command, data_root=tmp_path, working_dir=str(tmp_path / cwd))

    judge.here, judge.cited, judge.root = here, cited, tmp_path
    return judge


def test_the_id_that_started_this_is_stopped(world):
    res = world(f"gh pr merge 57 --squash --body 'Source-Commit: {FAKE}'", "body")
    assert res is not None and res.passed is False and res.scar_id == "S007"
    assert FAKE[:12] in res.reason and "git rev-parse" in res.reason


def test_real_ids_pass_from_either_repository(world):
    assert world(f"gh pr merge 57 --body 'Source-Commit: {world.cited}'", "body") is None
    assert world(f"git commit -m 'reverts {world.here.upper()}'", "body") is None


def test_an_id_from_a_repository_not_listed_is_stopped(world):
    assert world(f"git commit -m 'see {world.cited}'") is not None


def test_one_false_id_among_real_ones_is_stopped(world):
    res = world(f"git commit -m '{world.here} {FAKE} {world.cited}'", "body")
    assert res is not None and FAKE[:12] in res.reason and world.here[:12] not in res.reason


@pytest.mark.parametrize("text", [
    "no ids here", "short 7e8e891", "a" * 64, "token_" + "a" * 40, "0" * 40])
def test_text_that_is_not_a_full_commit_id_passes(world, text):
    assert world(f"git commit -m '{text}'", "body") is None


def test_what_cannot_be_checked_is_not_called_false(world):
    (world.root / "plain").mkdir()
    assert world(f"git commit -m {FAKE}", "missing-repo") is None
    assert world(f"git commit -m {FAKE}", cwd="plain") is None


def test_run_outside_a_repository_the_cited_ones_still_decide(world):
    """2026-12-28: the check ran in the data folder, which is no repository, and passed every id unasked."""
    (world.root / "plain").mkdir()
    assert world(f"git commit -m 'Source-Commit: {FAKE}'", "body", cwd="plain") is not None
    assert world(f"git commit -m 'Source-Commit: {world.cited}'", "body", cwd="plain") is None


def test_the_check_needs_nothing_from_the_harness():
    from pathlib import Path
    script = Path(sp.__file__).with_name("sha_check.py")
    done = subprocess.run([sys.executable, "-I", str(script)], input=b"", timeout=30)
    assert done.returncode == 0
