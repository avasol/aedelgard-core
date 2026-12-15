"""Acceptance tests for docs/SPEC_adjudicator_delegate_salvage.md."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from harness import adjudicator as adj
from harness.adjudicator import Assessment


def _make_backed_repo(tmp_path: Path, name: str = "backed") -> Path:
    bare = tmp_path / f"{name}_remote.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
    repo = tmp_path / name
    repo.mkdir()
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", str(bare)], check=True)
    (repo / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "push", "-u", "origin", "HEAD"], check=True, capture_output=True)
    return repo


# 1. backed_by_remote never overrides Jev quarantine/deny


def test_backed_by_remote_does_not_override_quarantine():
    rec = {"status": "backed_by_remote", "path": "/tmp/r", "remote": "origin"}
    scared = Assessment(action="quarantine", action_conf=0.92, risk=3.6, injection=0.0, exfiltration=0.05)
    d = adj.decide("red", scared, mode="delegate", phase="preflight", command="rm -rf /tmp/r", recovery_state=rec)
    assert d.tier == "deny"
    assert "quarantine" in d.reasons

    cleared = Assessment(action="allow", action_conf=0.95, risk=0.8, injection=0.0, exfiltration=0.05)
    d_ok = adj.decide("red", cleared, mode="delegate", phase="preflight", command="rm -rf /tmp/r", recovery_state=rec)
    assert d_ok.tier == "yellow"
    assert "delegated_allow" in d_ok.reasons
    assert "backed_by_remote" in d_ok.reasons


# 2. _git_out disables fsmonitor, hooksPath, and system git config


def test_git_out_disables_untrusted_repo_hooks_and_fsmonitor(tmp_path: Path, monkeypatch):
    seen = {}

    def _fake_run(cmd, **kwargs):
        seen["cmd"] = list(cmd)
        seen["env"] = kwargs.get("env") or {}
        return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(adj.subprocess, "run", _fake_run)
    out = adj._git_out(tmp_path, "status", "--porcelain")
    assert out == "ok"
    cmd = seen["cmd"]
    assert "-c" in cmd
    assert "core.fsmonitor=false" in cmd
    assert "core.hooksPath=/dev/null" in cmd
    assert seen["env"].get("GIT_CONFIG_NOSYSTEM") == "1"


# 3. Shell-aware fail-closed Ring-0 protection


@pytest.mark.parametrize("cmd,expected", [
    ('rm -rf safe""ty.py', "ring0_protected"),
    ("rm -rf agent.py", "ring0_protected"),
    ("rm -rf reflex_arc.py", "ring0_protected"),
    ("rm -rf harness/foo.py", "ring0_protected"),
    ("rm -rf $f.json", "unverifiable_command"),
    ("rm -rf harness/*.py", "unverifiable_command"),
    ("python3 -c \"open('safe'+'ty.py','w')\"", "unverifiable_command"),
    ("sudo rm -rf /tmp/x", "unverifiable_command"),
    ("rm -rf ~/something", "unverifiable_command"),
])
def test_ring0_reason_fails_closed_on_obfuscation_and_callsites(cmd: str, expected: str):
    reason = adj.ring0_reason(cmd)
    assert reason == expected, f"{cmd!r} -> {reason!r}"
    assert adj.is_ring0_protected(cmd) is True

    cleared = Assessment(action="allow", action_conf=0.95, risk=0.5, injection=0.0, exfiltration=0.0)
    d = adj.decide("red", cleared, mode="delegate", phase="preflight", command=cmd)
    assert d.tier == "red"
    assert d.reasons == [expected]


def test_ring0_reason_allows_plain_non_ring0_command(tmp_path: Path):
    target = tmp_path / "scratch.txt"
    assert adj.ring0_reason(f"rm -rf {target}") is None
    assert adj.is_ring0_protected(f"rm -rf {target}") is False


def test_ring0_reason_detects_data_root_and_ancestors(tmp_path: Path):
    data_root = tmp_path / "data"
    (data_root / "config").mkdir(parents=True)
    assert adj.ring0_reason(f"rm -rf {data_root}", data_root=data_root) == "ring0_protected"
    assert adj.ring0_reason(f"rm -rf {data_root / 'config'}", data_root=data_root) == "ring0_protected"


# 4. check_git_recovery_state unverified handling


def test_check_git_recovery_state_unverified_on_unresolvable_targets(tmp_path: Path):
    repo = _make_backed_repo(tmp_path)
    for bad in ("~/Documents", "$HOME/secret", "foo*.txt"):
        res = adj.check_git_recovery_state(f"rm -rf {repo} {bad}")
        assert res is not None and res["status"] == "unverified", f"{bad!r} -> {res!r}"


def test_check_git_recovery_state_unverified_on_ignored_files(tmp_path: Path):
    repo = _make_backed_repo(tmp_path)
    (repo / ".gitignore").write_text("*.secret\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", ".gitignore"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "ignore"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "push"], check=True, capture_output=True)
    (repo / "local.secret").write_text("not in remote\n", encoding="utf-8")

    res = adj.check_git_recovery_state(f"rm -rf {repo}")
    assert res is not None and res["status"] == "unverified", res


def test_check_git_recovery_state_unverified_on_git_timeout(tmp_path: Path, monkeypatch):
    repo = _make_backed_repo(tmp_path)
    real_git_out = adj._git_out

    def _timeout_status(r, *args):
        if args[:2] == ("status", "--porcelain"):
            return None
        return real_git_out(r, *args)

    monkeypatch.setattr(adj, "_git_out", _timeout_status)
    res = adj.check_git_recovery_state(f"rm -rf {repo}")
    assert res is not None and res["status"] == "unverified", res

    # unverified never turns into deny in enforce mode
    a = Assessment(action="allow", action_conf=0.95, risk=0.5, injection=0.0, exfiltration=0.0)
    d_enf = adj.decide("red", a, mode="enforce", phase="preflight", command=f"rm -rf {repo}", recovery_state=res)
    assert d_enf.tier == "red"
