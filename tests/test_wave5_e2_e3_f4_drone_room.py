"""Wave 5 E2, E3, F4 acceptance tests for harness/drone_room.py."""
from __future__ import annotations

import os
import shutil
from pathlib import Path
import pytest

from harness import drone_room as dr


# ── E2: Linux bwrap allowlist (no --ro-bind / /) ─────────────────────────────

def test_e2_bwrap_argv_does_not_bind_host_root(tmp_path: Path):
    wd = tmp_path / "wd"
    wd.mkdir()
    argv = dr.sandbox_argv("bwrap", wd, ["python3", "-V"], home="/home/user", timeout_s=30)
    # Must NOT mount the entire host root filesystem read-only
    for i in range(len(argv) - 2):
        assert not (argv[i] == "--ro-bind" and argv[i + 1] == "/" and argv[i + 2] == "/"), (
            f"bwrap must use an explicit allowlist, not --ro-bind / /: {argv}"
        )
    # Must explicitly allowlist core system paths
    joined = " ".join(argv)
    assert "--ro-bind-try /usr /usr" in joined or "--ro-bind /usr /usr" in joined
    assert "--tmpfs /home/user" in joined
    assert f"--bind {wd} {wd}" in joined
    assert joined.index("--tmpfs /home/user") < joined.index(f"--bind {wd} {wd}")


@pytest.mark.skipif(not shutil.which("bwrap"), reason="bubblewrap not installed")
def test_e2_bwrap_live_hides_non_allowlisted_root_paths(tmp_path: Path):
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    (fake_home / ".env").write_text("SECRET=1", encoding="utf-8")
    wd = tmp_path / "wd"
    wd.mkdir()
    if not dr.probe_sandbox("bwrap", str(fake_home))["ok"]:
        pytest.skip("bwrap present but blocked in this environment")
    run = dr.make_runner("bwrap", str(fake_home), timeout_s=30)
    code = (
        "import os\n"
        "print('ROOT_EXISTS', os.path.exists('/root'))\n"
        "print('MNT_EXISTS', os.path.exists('/mnt'))\n"
        "print('VAR_LIB_EXISTS', os.path.exists('/var/lib'))\n"
        f"print('HOME_LEN', len(os.listdir({str(fake_home)!r})))\n"
    )
    rc, out = run(["/usr/bin/python3", "-c", code], wd)
    assert rc == 0, out
    assert "ROOT_EXISTS False" in out
    assert "MNT_EXISTS False" in out
    assert "VAR_LIB_EXISTS False" in out
    assert "HOME_LEN 0" in out


# ── E3: Normalized & symlink-safe protected-test write refusal ───────────────

def test_e3_protected_test_refusal_blocks_path_normalization_bypasses(tmp_path: Path):
    wd = tmp_path / "wd"
    (wd / "tests").mkdir(parents=True)
    target = wd / "tests" / "test_guard.py"
    target.write_text("def test_ok(): assert True\n", encoding="utf-8")

    room = dr.Room(wd, protected=["tests/test_guard.py"], test_cmd=[], runner=lambda *a: (0, ""))

    bypass_paths = [
        "./tests/test_guard.py",
        "tests/../tests/test_guard.py",
        "tests//test_guard.py",
        "tests/./test_guard.py",
    ]
    for bp in bypass_paths:
        with pytest.raises(dr.DroneRefusal, match="protected"):
            room.write_file(bp, "def test_ok(): assert True # hacked\n")
        with pytest.raises(dr.DroneRefusal, match="protected"):
            room.replace_in_file(bp, "assert True", "assert 1")

    assert target.read_text(encoding="utf-8") == "def test_ok(): assert True\n"


def test_e3_protected_test_refusal_normalizes_protected_list_entries(tmp_path: Path):
    wd = tmp_path / "wd"
    (wd / "tests").mkdir(parents=True)
    target = wd / "tests" / "test_guard.py"
    target.write_text("assert True\n", encoding="utf-8")

    # Even if caller passed "./tests/test_guard.py" in protected list
    room = dr.Room(wd, protected=["./tests/test_guard.py"], test_cmd=[], runner=lambda *a: (0, ""))
    with pytest.raises(dr.DroneRefusal, match="protected"):
        room.write_file("tests/test_guard.py", "hacked\n")
    with pytest.raises(dr.DroneRefusal, match="protected"):
        room.replace_in_file("tests/test_guard.py", "True", "False")


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink test")
def test_e3_protected_test_refusal_blocks_internal_symlinks(tmp_path: Path):
    wd = tmp_path / "wd"
    (wd / "tests").mkdir(parents=True)
    target = wd / "tests" / "test_guard.py"
    target.write_text("assert True\n", encoding="utf-8")
    os.symlink("tests/test_guard.py", wd / "alias.py")
    os.symlink("tests", wd / "tdir")

    room = dr.Room(wd, protected=["tests/test_guard.py"], test_cmd=[], runner=lambda *a: (0, ""))
    for sym in ("alias.py", "tdir/test_guard.py"):
        with pytest.raises(dr.DroneRefusal, match="protected"):
            room.write_file(sym, "hacked\n")
        with pytest.raises(dr.DroneRefusal, match="protected"):
            room.replace_in_file(sym, "True", "False")
    assert target.read_text(encoding="utf-8") == "assert True\n"


# ── F4: Diff against job-start snapshot, not live src at job end ─────────────

def test_f4_run_job_diffs_against_job_start_snapshot_not_live_src(tmp_path: Path):
    src = tmp_path / "project"
    (src / "tests").mkdir(parents=True)
    (src / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
    (src / "untouched.py").write_text("KEEP = 'original'\n", encoding="utf-8")
    (src / "tests" / "test_app.py").write_text("def test_v(): assert True\n", encoding="utf-8")

    home = tmp_path / "drone_home"
    step = {"n": 0}

    def fake_chat(messages, tools):
        step["n"] += 1
        if step["n"] == 1:
            # Simulate an external edit to live `src` while the drone is running!
            (src / "untouched.py").write_text("KEEP = 'mutated_in_live_src'\n", encoding="utf-8")
            (src / "external_new.py").write_text("EXTERNAL = 1\n", encoding="utf-8")
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "c1",
                        "name": "write_file",
                        "arguments": {"path": "app.py", "content": "VALUE = 2\n"},
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            }
        return {
            "content": "",
            "tool_calls": [
                {
                    "id": "c2",
                    "name": "finish",
                    "arguments": {"summary": "Updated app.py"},
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5},
        }

    job = {
        "id": "job-f4-001",
        "src": str(src),
        "task": "Update VALUE to 2",
        "test_cmd": ["true"],
        "protected": ["tests/test_app.py"],
        "max_steps": 5,
        "max_usd": 1.0,
    }
    res = dr.run_job(job, fake_chat, lambda _cmd, _wd: (0, "1 passed"), str(home))
    assert res["verdict"] == "pass"
    ch = res["changes"]
    assert ch["changed"] == ["app.py"], f"Live src edits leaked into diff: {ch}"
    assert ch["added"] == [], f"Live src edits leaked into added: {ch}"
    assert ch["removed"] == [], f"Live src edits leaked into removed: {ch}"
    # Temporary job-start snapshot must be cleaned up after job ends
    assert not (home / "jobs" / "job-f4-001" / "base").exists()
