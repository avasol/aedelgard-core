"""Guard against failed drone archive commits landing on a branch."""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "packaging" / "hooks" / "pre-push"
_FAILED = re.compile(r"^drone archive [^ ]+ \(fail\)$")
# Two pre-existing failed archives merged historically (grandfathered by SHA).
GRANDFATHERED = frozenset({"c6f76f8", "3e49c55"})


def _git(*args: str, cwd: Path = ROOT) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)


def test_no_new_failed_drone_archive_commits_on_branch():
    # Full hashes: git lengthens %h as the repository grows (7 -> 8 chars on CI
    # on 2026-12-16), which once let the grandfathered pair stop matching.
    log = _git("log", "--format=%H %s").stdout.splitlines()
    bad = [
        line for line in log
        if _FAILED.match(line.split(" ", 1)[1] if " " in line else "")
        and not line.startswith(tuple(GRANDFATHERED))
    ]
    assert bad == [], f"failed drone archive commit(s) on this branch: {bad}"


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "r"
    repo.mkdir()
    _git("init", "-q", cwd=repo)
    _git("config", "user.email", "t@example.com", cwd=repo)
    _git("config", "user.name", "T", cwd=repo)
    _git("commit", "-q", "--allow-empty", "-m", "base", cwd=repo)
    return repo


def _push_hook(repo: Path, sha: str) -> subprocess.CompletedProcess:
    line = f"refs/heads/main {sha} refs/heads/main {'0' * 40}\n"
    return subprocess.run(
        ["sh", str(HOOK), "origin", "url"],
        cwd=repo,
        input=line,
        capture_output=True,
        text=True,
    )


def test_pre_push_refuses_failed_drone_archive(tmp_path: Path):
    repo = _repo(tmp_path)
    _git("commit", "-q", "--allow-empty", "-m", "drone archive abc123 (fail)", cwd=repo)
    r = _push_hook(repo, _git("rev-parse", "HEAD", cwd=repo).stdout.strip())
    assert r.returncode == 1
    assert "drone archive abc123 (fail)" in r.stderr


def test_pre_push_allows_passed_drone_archive(tmp_path: Path):
    repo = _repo(tmp_path)
    _git("commit", "-q", "--allow-empty", "-m", "drone archive abc123 (pass)", cwd=repo)
    r = _push_hook(repo, _git("rev-parse", "HEAD", cwd=repo).stdout.strip())
    assert r.returncode == 0, r.stderr


def test_pre_push_hook_is_executable():
    assert HOOK.is_file(), f"missing {HOOK}"
    assert os.access(HOOK, os.X_OK), f"{HOOK} must be executable"


def test_pre_push_hook_classified_as_non_shipped_tooling():
    import sys

    import pytest

    # packaging/release.py is export-ignored, so it is absent from a public
    # export; import nothing and skip cleanly instead of failing with
    # ModuleNotFoundError.
    if not (ROOT / "packaging" / "release.py").is_file():
        pytest.skip("packaging/release.py is excluded from public export")

    sys.path.insert(0, str(ROOT / "packaging"))
    import release  # type: ignore
    assert release.classify(["packaging/hooks/pre-push"]) == (False, False, False, False)
