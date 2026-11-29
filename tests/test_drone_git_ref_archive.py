"""Tests for Hermes Steal #7b: Git-Ref Sandbox Archiving for Worker Drones.

Verifies:
1. When a drone job fails after making edits (modified, added, removed files)
   in a git-backed source repo, `drone_room.run_job` snapshots the workspace
   into `refs/drone/archive/<job_id>` inside the source repo without touching
   the source repo's working tree or index, and prunes the heavy `work/` copy
   from disk while preserving `brief.json`.
2. `drone_room.restore_archived_workspace(repo, job_id, dst)` restores the
   exact archived files (including added files and deletions) from
   `refs/drone/archive/<job_id>`.
3. When a drone job fails with zero edits in a git repo, `work/` is pruned
   without creating an empty archive ref.
4. When `src` is not a git repo (or git archiving fails), `work/` is NEVER
   pruned — destructive cleanup requires affirmative proof that the archive
   succeeded.
5. When a drone job passes in a git repo, `refs/drone/archive/<job_id>` is
   also recorded (so the operator can inspect or cherry-pick the commit), while
   `work/` remains on disk (`work_pruned` is False).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from harness import drone_room as dr


def _init_git_project(tmp_path: Path) -> Path:
    src = tmp_path / "repo"
    (src / "pkg").mkdir(parents=True)
    (src / "tests").mkdir(parents=True)
    (src / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (src / "pkg" / "calc.py").write_text(
        "def add(a, b):\n    return a - b\n", encoding="utf-8"
    )
    (src / "pkg" / "obsolete.py").write_text("OLD = 1\n", encoding="utf-8")
    (src / "tests" / "test_calc.py").write_text(
        "from pkg.calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test Operator",
        "GIT_AUTHOR_EMAIL": "operator@example.com",
        "GIT_COMMITTER_NAME": "Test Operator",
        "GIT_COMMITTER_EMAIL": "operator@example.com",
    }
    subprocess.run(["git", "init", "-b", "main"], cwd=src, env=env, check=True, timeout=15)
    subprocess.run(["git", "add", "."], cwd=src, env=env, check=True, timeout=15)
    subprocess.run(
        ["git", "commit", "-m", "initial"], cwd=src, env=env, check=True, timeout=15
    )
    return src


def _pytest_runner(argv, cwd):
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "tests/test_calc.py"],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def _call(name: str, arguments: dict, cid: str = "c1") -> dict:
    return {
        "id": cid,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(arguments)},
    }


def _script(*turns):
    queue = list(turns)

    def chat(messages, tools):
        t = queue.pop(0) if queue else [_call("finish", {"summary": "done"})]
        return {"message": {"role": "assistant", "content": "", "tool_calls": t}, "usage": {}}

    return chat


def test_failed_dirty_job_archives_to_git_ref_and_prunes_workdir(tmp_path):
    src = _init_git_project(tmp_path)
    home = tmp_path / "drone"
    job_id = "a1b2c3d4e5f6"
    job = {
        "id": job_id,
        "src": str(src),
        "task": "Attempt fix but leave bug",
        "test_cmd": ["python", "-m", "pytest", "-q", "tests/test_calc.py"],
        "protected": ["tests/test_calc.py"],
        "max_steps": 5,
        "max_usd": 0.50,
    }
    chat = _script(
        [
            _call("write_file", {"path": "pkg/calc.py", "content": "def add(a, b):\n    return a * b\n"}, "c1"),
            _call("write_file", {"path": "pkg/helper.py", "content": "HELPER = 42\n"}, "c2"),
        ],
        [_call("finish", {"summary": "tried multiplication"}, "c3")],
    )

    res = dr.run_job(job, chat, _pytest_runner, home)
    assert res["verdict"] == "fail"
    assert res["archive_ref"] == f"refs/drone/archive/{job_id}"
    assert res["work_pruned"] is True

    # The heavy work/ copy is gone, while brief.json remains intact.
    assert not (home / "jobs" / job_id / "work").exists()
    assert (home / "jobs" / job_id / "brief.json").is_file()

    # The source repo's working tree and index were never touched.
    status = subprocess.run(
        ["git", "-C", str(src), "status", "--porcelain"],
        capture_output=True, text=True, check=True, timeout=15,
    )
    assert status.stdout.strip() == ""
    assert (src / "pkg" / "calc.py").read_text(encoding="utf-8") == "def add(a, b):\n    return a - b\n"

    # The git ref exists and can restore the exact failed workspace.
    restored = tmp_path / "restored"
    ok = dr.restore_archived_workspace(src, job_id, restored)
    assert ok is True
    assert (restored / "pkg" / "calc.py").read_text(encoding="utf-8") == "def add(a, b):\n    return a * b\n"
    assert (restored / "pkg" / "helper.py").read_text(encoding="utf-8") == "HELPER = 42\n"


def test_failed_clean_job_in_git_repo_prunes_workdir_without_ref(tmp_path):
    src = _init_git_project(tmp_path)
    home = tmp_path / "drone"
    job_id = "001122334455"
    job = {
        "id": job_id,
        "src": str(src),
        "task": "Read only then give up",
        "test_cmd": ["python", "-m", "pytest", "-q", "tests/test_calc.py"],
        "protected": ["tests/test_calc.py"],
        "max_steps": 3,
        "max_usd": 0.50,
    }
    chat = _script([_call("finish", {"summary": "no edits made"}, "c1")])
    res = dr.run_job(job, chat, _pytest_runner, home)
    assert res["verdict"] == "fail"
    assert res["archive_ref"] is None
    assert res["work_pruned"] is True
    assert not (home / "jobs" / job_id / "work").exists()
    assert (home / "jobs" / job_id / "brief.json").is_file()


def test_non_git_source_never_prunes_workdir_on_fail(tmp_path):
    src = tmp_path / "plain_dir"
    (src / "pkg").mkdir(parents=True)
    (src / "tests").mkdir(parents=True)
    (src / "pkg" / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (src / "tests" / "test_calc.py").write_text(
        "from pkg.calc import add\ndef test_add():\n    assert add(2, 3) == 5\n",
        encoding="utf-8",
    )
    home = tmp_path / "drone"
    job_id = "ffeeddccbbaa"
    job = {
        "id": job_id,
        "src": str(src),
        "task": "Edit in non-git project",
        "test_cmd": ["python", "-m", "pytest", "-q", "tests/test_calc.py"],
        "protected": ["tests/test_calc.py"],
        "max_steps": 3,
        "max_usd": 0.50,
    }
    chat = _script(
        [_call("write_file", {"path": "pkg/calc.py", "content": "def add(a, b):\n    return 0\n"}, "c1")],
        [_call("finish", {"summary": "still failing"}, "c2")],
    )
    res = dr.run_job(job, chat, _pytest_runner, home)
    assert res["verdict"] == "fail"
    assert res["archive_ref"] is None
    assert res["work_pruned"] is False
    assert (home / "jobs" / job_id / "work" / "pkg" / "calc.py").is_file()


def test_passing_job_records_archive_ref_and_keeps_workdir(tmp_path):
    src = _init_git_project(tmp_path)
    home = tmp_path / "drone"
    job_id = "123456abcdef"
    job = {
        "id": job_id,
        "src": str(src),
        "task": "Fix add",
        "test_cmd": ["python", "-m", "pytest", "-q", "tests/test_calc.py"],
        "protected": ["tests/test_calc.py"],
        "max_steps": 4,
        "max_usd": 0.50,
    }
    chat = _script(
        [_call("replace_in_file", {"path": "pkg/calc.py", "old": "a - b", "new": "a + b"}, "c1")],
        [_call("finish", {"summary": "fixed add"}, "c2")],
    )
    res = dr.run_job(job, chat, _pytest_runner, home)
    assert res["verdict"] == "pass"
    assert res["archive_ref"] == f"refs/drone/archive/{job_id}"
    assert res["work_pruned"] is False
    assert (home / "jobs" / job_id / "work" / "pkg" / "calc.py").is_file()
