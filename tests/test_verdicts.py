"""V1 — THE VERDICT (docs/SPEC_convoy8.md, V1)."""
import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

import pytest

from harness import verdicts as vd

ROOT = Path(__file__).resolve().parent.parent


def _git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


def _repo(tmp_path, tests=None):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "requirements.txt").write_text("pytest\n")
    for name, body in (tests or {"test_ok.py": "def test_a():\n    assert True\n"}).items():
        (repo / name).write_text(body)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    return repo


COUNTS = {"passed": 10, "failed": 0, "skipped": 2, "errors": 0, "failed_ids": []}


# ── keys ─────────────────────────────────────────────────────────────────

def test_tree_key_clean_dirty_and_not_git(tmp_path):
    repo = _repo(tmp_path)
    key = vd.tree_key(repo)
    assert key == _git(repo, "rev-parse", "HEAD^{tree}")
    (repo / "test_ok.py").write_text("def test_a():\n    assert 1\n")
    assert vd.tree_key(repo) is None
    _git(repo, "checkout", "--", "test_ok.py")
    (repo / "untracked.txt").write_text("x")
    assert vd.tree_key(repo) == key
    (tmp_path / "plain").mkdir()
    assert vd.tree_key(tmp_path / "plain") is None


def test_tree_key_same_bytes_same_key(tmp_path):
    repo = _repo(tmp_path)
    k1 = vd.tree_key(repo)
    _git(repo, "commit", "-q", "--allow-empty", "-m", "empty")
    assert vd.tree_key(repo) == k1


def test_env_key_deterministic_and_sensitive(tmp_path):
    repo = _repo(tmp_path)
    a = vd.env_key(repo, python="3.12.3")
    assert a == vd.env_key(repo, python="3.12.3") and len(a) == 16
    int(a, 16)
    assert vd.env_key(repo, python="3.13.0") != a
    (repo / "requirements.txt").write_text("pytest\nrequests\n")
    assert vd.env_key(repo, python="3.12.3") != a
    (repo / "requirements.txt").unlink()
    assert vd.env_key(repo, python="3.12.3") != a  # missing file still yields a key


# ── parse ────────────────────────────────────────────────────────────────

def test_parse_summary_kinds():
    assert vd.parse_summary("....\n4472 passed, 15 skipped in 301.2s\n") == {
        "passed": 4472, "failed": 0, "skipped": 15, "errors": 0, "failed_ids": []}
    out = ("FAILED tests/test_a.py::test_x - AssertionError: no\n"
           "ERROR tests/test_b.py::test_y\n"
           "========= 3 failed, 10 passed, 1 error, 2 xfailed, 4 warnings in 2.0s =========\n")
    r = vd.parse_summary(out)
    assert (r["passed"], r["failed"], r["skipped"], r["errors"]) == (10, 3, 0, 1)
    assert r["failed_ids"] == ["tests/test_a.py::test_x", "tests/test_b.py::test_y"]
    assert vd.parse_summary("== no tests ran in 0.01s ==") == {
        "passed": 0, "failed": 0, "skipped": 0, "errors": 0, "failed_ids": []}
    assert vd.parse_summary("nothing that looks like pytest") is None


def test_parse_summary_takes_the_last_line():
    out = "1 passed in 0.1s\nlater stuff\n2 failed, 5 passed in 1.0s\n"
    r = vd.parse_summary(out)
    assert (r["passed"], r["failed"]) == (5, 2)


# ── store ────────────────────────────────────────────────────────────────

def test_record_lookup_and_changed(tmp_path):
    s = tmp_path / "store"
    r1 = vd.record(s, tree="t" * 40, env="e" * 16, sha="a" * 40, counts=COUNTS, duration_s=3.5, argv=["-q"])
    assert r1["previous"] is None and r1["changed"] is False
    got = vd.lookup(s, "t" * 40, "e" * 16)
    assert (got["passed"], got["skipped"], got["failed_ids"]) == (10, 2, [])
    r2 = vd.record(s, tree="t" * 40, env="e" * 16, sha="b" * 40, counts=COUNTS, duration_s=3.0, argv=["-q"])
    assert r2["previous"]["sha"] == "a" * 40 and r2["changed"] is False
    flaky = dict(COUNTS, passed=9, failed=1, failed_ids=["tests/t.py::x"])
    r3 = vd.record(s, tree="t" * 40, env="e" * 16, sha="b" * 40, counts=flaky, duration_s=3.0, argv=["-q"])
    assert r3["changed"] is True
    assert vd.lookup(s, "t" * 40, "e" * 16)["failed_ids"] == ["tests/t.py::x"]
    assert vd.lookup(s, "t" * 40, "f" * 16) is None
    assert vd.lookup(s, None, "e" * 16) is None


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX mode bits")
def test_store_is_private(tmp_path):
    s = tmp_path / "store"
    vd.record(s, tree="t" * 40, env="e" * 16, sha="a" * 40, counts=COUNTS, duration_s=1, argv=[])
    assert os.stat(s / "verdicts.sqlite3").st_mode & 0o777 == 0o600


def test_default_store_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path / "root"))
    assert Path(vd.default_store_dir()) == tmp_path / "root" / "local"
    monkeypatch.delenv("AEDELGARD_DATA_DIR")
    assert Path(vd.default_store_dir()) == Path.home() / ".local" / "share" / "aedelgard" / "local"


# ── CLI ──────────────────────────────────────────────────────────────────

def _cli(*args, cwd=ROOT):
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    env.pop("PYTEST_ADDOPTS", None)
    return subprocess.run([sys.executable, "-m", "harness.verdicts", *args], cwd=str(cwd),
                          capture_output=True, text=True, env=env, timeout=240)


def test_cli_run_records_then_reuses(tmp_path):
    repo = _repo(tmp_path)
    store = tmp_path / "store"
    p = _cli("run", "--repo", str(repo), "--store", str(store), "--", "-q", "-p", "no:cacheprovider")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "VERDICT " in p.stdout and "1 passed" in p.stdout
    tree = vd.tree_key(repo)
    assert vd.lookup(store, tree, vd.env_key(repo))["passed"] == 1
    p = _cli("run", "--repo", str(repo), "--store", str(store), "--reuse", "--", "-q", "-p", "no:cacheprovider")
    assert p.returncode == 0 and "REUSED verdict " + tree[:12] in p.stdout
    p = _cli("show", "--repo", str(repo), "--store", str(store))
    assert p.returncode == 0 and tree[:12] in p.stdout


def test_cli_failing_suite_exit_code_and_ids(tmp_path):
    repo = _repo(tmp_path, {"test_bad.py": "def test_no():\n    assert False\n"})
    store = tmp_path / "store"
    p = _cli("run", "--repo", str(repo), "--store", str(store), "--", "-q", "-p", "no:cacheprovider")
    assert p.returncode == 1
    got = vd.lookup(store, vd.tree_key(repo), vd.env_key(repo))
    assert got["failed"] == 1 and got["failed_ids"] == ["test_bad.py::test_no"]
    p = _cli("run", "--repo", str(repo), "--store", str(store), "--reuse", "--", "-q")
    assert p.returncode == 1 and "REUSED" in p.stdout


def test_cli_dirty_tree_is_not_recorded(tmp_path):
    repo = _repo(tmp_path)
    store = tmp_path / "store"
    (repo / "test_ok.py").write_text("def test_a():\n    assert True\n\ndef test_b():\n    pass\n")
    p = _cli("run", "--repo", str(repo), "--store", str(store), "--reuse", "--", "-q", "-p", "no:cacheprovider")
    assert p.returncode == 0 and "NOT RECORDED" in p.stdout and "2 passed" in p.stdout
    p = _cli("show", "--repo", str(repo), "--store", str(store))
    assert p.returncode == 1 and "no verdict" in p.stdout


def test_release_gate_untouched():
    rel_path = ROOT / "packaging" / "release.py"
    if not rel_path.exists():
        pytest.skip("packaging/release.py is excluded from public export")
    src = rel_path.read_text(encoding="utf-8")
    assert "verdicts" not in src
