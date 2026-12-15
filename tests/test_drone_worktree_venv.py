"""Acceptance tests for git worktree venv resolution and requirements staleness tracking."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness import runtime


def _make_fake_runtime(data_root: Path) -> Path:
    pins = runtime.load_pins()
    version = pins["version"]
    key = runtime.platform_key()
    pin = pins["platforms"][key]
    vdir = runtime.runtime_root(data_root) / version
    py = vdir / pin["exe"]
    py.parent.mkdir(parents=True, exist_ok=True)
    py.write_text("#!/bin/sh\n", encoding="utf-8")
    marker = {
        "version": version,
        "platform": key,
        "sha256": pin["sha256"],
        "exe": pin["exe"],
    }
    (vdir / runtime.MARKER).write_text(json.dumps(marker), encoding="utf-8")
    return py


def _make_fake_venv(data_root: Path, project: Path, *, marker_extra: dict | None = None) -> Path:
    venv = runtime.venv_dir(data_root, project)
    py = runtime._venv_python(venv)
    py.parent.mkdir(parents=True, exist_ok=True)
    py.write_text("#!/bin/sh\n", encoding="utf-8")
    marker = {"project": os.path.realpath(str(project)), "runtime_version": "3.13.16+20261009"}
    if marker_extra:
        marker.update(marker_extra)
    (venv / runtime.VENV_MARKER).write_text(json.dumps(marker), encoding="utf-8")
    return venv


def _make_worktree(tmp_path: Path, *, relative_gitdir: bool = False, use_commondir: bool = False):
    main_repo = tmp_path / "main_repo"
    wt_gitdir = main_repo / ".git" / "worktrees" / "wt-feature"
    wt_gitdir.mkdir(parents=True, exist_ok=True)
    if use_commondir:
        (wt_gitdir / "commondir").write_text("../..\n", encoding="utf-8")

    wt = tmp_path / "wt-feature"
    wt.mkdir(parents=True, exist_ok=True)
    gitdir_val = os.path.relpath(wt_gitdir, wt) if relative_gitdir else str(wt_gitdir)
    (wt / ".git").write_text(f"gitdir: {gitdir_val}\n", encoding="utf-8")
    return main_repo, wt


def test_git_worktree_main_root_resolves_absolute_relative_and_commondir(tmp_path):
    main1, wt1 = _make_worktree(tmp_path / "case1", relative_gitdir=False)
    assert runtime._git_worktree_main_root(wt1) == main1.resolve()

    main2, wt2 = _make_worktree(tmp_path / "case2", relative_gitdir=True)
    assert runtime._git_worktree_main_root(wt2) == main2.resolve()

    main3, wt3 = _make_worktree(tmp_path / "case3", relative_gitdir=False, use_commondir=True)
    assert runtime._git_worktree_main_root(wt3) == main3.resolve()


def test_git_worktree_main_root_returns_none_for_normal_repo_or_bad_git_file(tmp_path):
    normal = tmp_path / "normal"
    (normal / ".git").mkdir(parents=True)
    assert runtime._git_worktree_main_root(normal) is None

    plain = tmp_path / "plain"
    plain.mkdir()
    assert runtime._git_worktree_main_root(plain) is None

    malformed = tmp_path / "malformed"
    malformed.mkdir()
    (malformed / ".git").write_text("not a gitdir line\n", encoding="utf-8")
    assert runtime._git_worktree_main_root(malformed) is None


def test_resolve_test_cmd_falls_back_to_main_repo_venv_for_worktree(tmp_path):
    data_root = tmp_path / "data"
    _make_fake_runtime(data_root)
    main_repo, wt = _make_worktree(tmp_path / "repos")
    (wt / "requirements.lock").write_text("pytest==8.0.0\n", encoding="utf-8")
    main_venv = _make_fake_venv(data_root, main_repo)

    argv, kind, binds = runtime.resolve_test_cmd(data_root, wt, ["python", "-m", "pytest", "-q"])

    assert kind == "venv"
    assert argv[0] == str(runtime._venv_python(main_venv))
    assert argv[1:] == ["-m", "pytest", "-q"]
    assert str(main_venv) in binds


def test_resolve_test_cmd_prefers_explicit_worktree_venv_over_main_repo(tmp_path):
    data_root = tmp_path / "data"
    _make_fake_runtime(data_root)
    main_repo, wt = _make_worktree(tmp_path / "repos")
    _make_fake_venv(data_root, main_repo)
    wt_venv = _make_fake_venv(data_root, wt)

    argv, kind, binds = runtime.resolve_test_cmd(data_root, wt, ["python", "-m", "pytest"])

    assert kind == "venv"
    assert argv[0] == str(runtime._venv_python(wt_venv))
    assert str(wt_venv) in binds


def test_resolve_test_cmd_refusal_points_to_main_repo_when_worktree_has_no_venv(tmp_path):
    data_root = tmp_path / "data"
    _make_fake_runtime(data_root)
    main_repo, wt = _make_worktree(tmp_path / "repos")
    (wt / "requirements.lock").write_text("pytest==8.0.0\n", encoding="utf-8")

    with pytest.raises(runtime.RuntimeRefusal) as exc:
        runtime.resolve_test_cmd(data_root, wt, ["python", "-m", "pytest"])

    assert str(main_repo.resolve()) in str(exc.value)
    assert "requirements.lock" in str(exc.value)


def test_install_requirements_records_sha256_and_staleness_detects_drift(tmp_path):
    data_root = tmp_path / "data"
    _make_fake_runtime(data_root)
    main_repo, wt = _make_worktree(tmp_path / "repos")
    req_content = "flask==3.1.3\nmempalace==3.12.0\n"
    (main_repo / "requirements.txt").write_text(req_content, encoding="utf-8")
    (wt / "requirements.txt").write_text(req_content, encoding="utf-8")
    main_venv = _make_fake_venv(data_root, main_repo)

    # Before install, marker has no requirements_sha256 -> stale
    stale_before = runtime.venv_requirements_stale(data_root, wt)
    assert stale_before is not None
    assert stale_before["file"] == "requirements.txt"
    assert stale_before["recorded_sha256"] is None

    def _fake_run(*args, **kwargs):
        return SimpleNamespace(returncode=0, stdout="Successfully installed", stderr="")

    res = runtime.install_requirements(data_root, main_repo, run=_fake_run)
    assert res["installed"] is True

    expected_sha = hashlib.sha256(req_content.encode("utf-8")).hexdigest()
    marker = json.loads((main_venv / runtime.VENV_MARKER).read_text(encoding="utf-8"))
    assert marker["requirements_file"] == "requirements.txt"
    assert marker["requirements_sha256"] == expected_sha
    assert marker["runtime_version"] == "3.13.16+20261009"  # preserved

    # Matching worktree sees fresh venv -> None
    assert runtime.venv_requirements_stale(data_root, wt) is None

    # Mutate worktree requirements -> stale detected
    (wt / "requirements.txt").write_text(req_content + "httpx==0.28.0\n", encoding="utf-8")
    stale_after = runtime.venv_requirements_stale(data_root, wt)
    assert stale_after is not None
    assert stale_after["recorded_sha256"] == expected_sha
    assert stale_after["current_sha256"] != expected_sha
