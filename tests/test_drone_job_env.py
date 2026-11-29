"""docs/SPEC_drone_job_env.md §2 — the sandbox finds the body's browser store."""
import os
import subprocess

from harness import drone_room as dr
from harness import drone_win as dw


# ── §1 withdrawn ─────────────────────────────────────────────────────────
# The first §1 ("honour the job's own venv") was withdrawn 2026-10-14 by the ONE PYTHON law
# (docs/SPEC_drone_job_env.md §1): it let the host's Python in. Its three tests were removed
# 2026-10-15; the ONE PYTHON tests replace them.


# ── §2 the browser store is findable ──────────────────────────────────────

def test_bwrap_passes_the_browser_store_only_when_bound(tmp_path, monkeypatch):
    store = tmp_path / "browsers"; store.mkdir()
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(store))
    a = dr.sandbox_argv("bwrap", tmp_path / "wd", ["x"], home=str(tmp_path / "h"), timeout_s=5, ro_binds=[str(store)])
    s = " ".join(a)
    assert f"--setenv PLAYWRIGHT_BROWSERS_PATH {store}" in s
    assert s.index("--clearenv") < s.index("--setenv PLAYWRIGHT_BROWSERS_PATH")
    b = " ".join(dr.sandbox_argv("bwrap", tmp_path / "wd", ["x"], home=str(tmp_path / "h"), timeout_s=5))
    assert "PLAYWRIGHT_BROWSERS_PATH" not in b


def test_bwrap_does_not_pass_a_store_that_is_not_the_bodys(tmp_path, monkeypatch):
    store = tmp_path / "browsers"; store.mkdir()
    other = tmp_path / "other"; other.mkdir()
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(store))
    s = " ".join(dr.sandbox_argv("bwrap", tmp_path / "wd", ["x"], home=str(tmp_path / "h"), timeout_s=5,
                                 ro_binds=[str(other)]))
    assert "PLAYWRIGHT_BROWSERS_PATH" not in s
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH")
    s = " ".join(dr.sandbox_argv("bwrap", tmp_path / "wd", ["x"], home=str(tmp_path / "h"), timeout_s=5,
                                 ro_binds=[str(store)]))
    assert "PLAYWRIGHT_BROWSERS_PATH" not in s


def test_sandbox_exec_runner_env_carries_the_store(tmp_path, monkeypatch):
    store = tmp_path / "browsers"; store.mkdir()
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(store))
    monkeypatch.setenv("SECRET_TOKEN", "nope")
    envs = []

    def fake_run(cmd, **kw):
        envs.append(kw.get("env"))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(dr.subprocess, "run", fake_run)
    wd = tmp_path / "wd"; wd.mkdir()
    dr.make_runner("sandbox-exec", str(tmp_path / "h"), 5, ro_binds=[str(store)])(["x"], wd)
    dr.make_runner("sandbox-exec", str(tmp_path / "h"), 5)(["x"], wd)
    assert envs[0]["PLAYWRIGHT_BROWSERS_PATH"] == os.path.realpath(str(store))
    assert "PLAYWRIGHT_BROWSERS_PATH" not in envs[1]
    assert all("SECRET_TOKEN" not in e for e in envs)


def test_appcontainer_plan_env_carries_the_store(monkeypatch):
    store = "C:\\Users\\u\\.aedelgard\\browsers"
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", store)
    kw = dict(which=lambda n: "C:\\Py\\python.exe", system_root="C:\\Windows",
              program_files="C:\\Program Files", read_text=lambda p: None)
    wd = "C:\\Users\\u\\AppData\\Local\\Temp\\drone-job1"
    p = dw.plan(wd, ["python", "-m", "pytest"], "C:\\Users\\u", 30, ro_binds=[store.upper()], **kw)
    assert p["env"]["PLAYWRIGHT_BROWSERS_PATH"].lower() == store.lower()
    q = dw.plan(wd, ["python", "-m", "pytest"], "C:\\Users\\u", 30, **kw)
    assert "PLAYWRIGHT_BROWSERS_PATH" not in q["env"]
