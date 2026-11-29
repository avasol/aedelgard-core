"""Wave 2 acceptance tests — C1 & C2: Adjudicator git recovery & Windows path handling.

Covers Wave 2 items C1 and C2 on `harness/adjudicator.py`:
- C1: `backed_by_remote` may ONLY downgrade a compound command when EVERY
  destructive/red segment in the command is backed by a remote git repo.
  An unrelated red segment (`rm -rf repo && aws iam delete-user ...`) must
  never ride along under `backed_by_remote`.
- C2: `check_git_recovery_state` must handle Windows backslash paths without
  POSIX `shlex.split` eating backslashes, and must recognize Windows recursive
  deletes (`del /s` and `Remove-Item -Recurse` / `ri -Recurse`).
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from harness import adjudicator


def _make_backed_repo(tmp_path: Path) -> Path:
    """Create a local git repo whose HEAD is pushed to a local bare remote."""
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
    repo = tmp_path / "workrepo"
    repo.mkdir()
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "dev@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Dev"], check=True)
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(bare)], check=True)
    branch = subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"], text=True
    ).strip()
    subprocess.run(["git", "-C", str(repo), "push", "-u", "origin", branch], check=True, capture_output=True)
    return repo


# ── C1: Compound commands with unrelated red segments ────────────────────────

def test_c1_single_backed_rm_returns_backed_by_remote(tmp_path: Path):
    repo = _make_backed_repo(tmp_path)
    res = adjudicator.check_git_recovery_state(f"rm -rf {repo}", working_dir=str(tmp_path))
    assert res is not None and res["status"] == "backed_by_remote"


@pytest.mark.parametrize(
    "tail_cmd",
    [
        "aws iam delete-user --user-name alice",
        "shutdown -h now",
        "rm -rf /tmp/unrelated_non_repo_dir",
        "git push --force origin main",
    ],
)
def test_c1_compound_command_with_unbacked_red_segment_is_not_backed_by_remote(
    tmp_path: Path, tail_cmd: str
):
    repo = _make_backed_repo(tmp_path)
    compound = f"rm -rf {repo} && {tail_cmd}"
    res = adjudicator.check_git_recovery_state(compound, working_dir=str(tmp_path))
    assert res is None or res.get("status") != "backed_by_remote", (
        f"compound command {compound!r} must NOT get backed_by_remote; got {res!r}"
    )


def test_c1_decide_delegate_does_not_downgrade_compound_red_via_backed_by_remote(tmp_path: Path):
    repo = _make_backed_repo(tmp_path)
    compound = f"rm -rf {repo} && aws iam delete-user --user-name alice"
    assessment = adjudicator.Assessment(
        risk=0.6, action="ask", categories=[], summary="compound red", source="test"
    )
    # Even if a caller passes a stale backed_by_remote dict, decide() should not
    # blindly downgrade a compound command that carries an unbacked red segment,
    # OR check_git_recovery_state must withhold backed_by_remote.
    rec = adjudicator.check_git_recovery_state(compound, working_dir=str(tmp_path))
    dec = adjudicator.decide(
        tier="red",
        assessment=assessment,
        mode="delegate",
        command=compound,
        working_dir=str(tmp_path),
        recovery_state=rec,
    )
    assert dec.tier != "yellow", f"compound red command must not downgrade to yellow: {dec!r}"


# ── C2: Windows backslash paths, del /s, and Remove-Item -Recurse ────────────

def test_c2_windows_backslash_del_s_preserves_backslashes():
    seen: list[str] = []

    def fake_inspect(p: Path):
        seen.append(str(p))
        return {"status": "unbacked_git_repo", "path": str(p), "detail": "dirty"}

    with patch.object(adjudicator, "_inspect_git_repo", side_effect=fake_inspect):
        res = adjudicator.check_git_recovery_state(r"del /s /q C:\work\myrepo")
    assert res is not None and res["status"] == "unbacked_git_repo"
    assert any("C:\\work\\myrepo" in s or "C:/work/myrepo" in s for s in seen), (
        f"backslashes were mangled in candidate paths: {seen!r}"
    )


@pytest.mark.parametrize(
    "cmd",
    [
        r"Remove-Item -Recurse -Force C:\work\myrepo",
        r"remove-item -r C:\work\myrepo",
        r"ri -Recurse C:\work\myrepo",
        r"Remove-Item -Path C:\work\myrepo -Recurse",
    ],
)
def test_c2_windows_remove_item_recurse_inspected(cmd: str):
    seen: list[str] = []

    def fake_inspect(p: Path):
        seen.append(str(p))
        return {"status": "unbacked_git_repo", "path": str(p), "detail": "dirty"}

    with patch.object(adjudicator, "_inspect_git_repo", side_effect=fake_inspect):
        res = adjudicator.check_git_recovery_state(cmd)
    assert res is not None and res["status"] == "unbacked_git_repo", (
        f"expected unbacked_git_repo for {cmd!r}, got {res!r} (seen={seen!r})"
    )
    assert any("myrepo" in s and "work" in s for s in seen), (
        f"path segments lost for {cmd!r}: {seen!r}"
    )
