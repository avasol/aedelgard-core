"""docs/SPEC_drone_job_env.md §1 — ONE PYTHON: drone builds run on Aedelgard's pinned
runtime, or they refuse. The host's Python is never consulted, never a fallback.

Law by design order 2026-10-14. Planner-written (Galadriel); protected.
"""
import json
import sys
from pathlib import Path

import pytest

from harness import drone_room
from harness import drone_service as ds
from harness import drone_setup
from harness import runtime as rt
from tests.test_drone_service import _proj
from tests.test_runtime_drone import _real_runtime, env  # noqa: F401  (fixture re-used)

posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shim runtime")


@pytest.fixture()
def no_host(monkeypatch):
    """The host's Python must never be looked for: any call fails the test."""
    def boom(*a, **k):
        raise AssertionError("ONE PYTHON: system_python must never be consulted")
    monkeypatch.setattr(rt, "system_python", boom, raising=False)


def _dirs(tmp_path):
    data = tmp_path / "d"; data.mkdir(exist_ok=True)
    proj = tmp_path / "p"; proj.mkdir(exist_ok=True)
    return data, proj


# ── resolve_test_cmd ───────────────────────────────────────────────────────

def test_resolve_without_runtime_refuses_with_a_remedy(tmp_path, no_host):
    data, proj = _dirs(tmp_path)
    with pytest.raises(rt.RuntimeRefusal) as exc:
        rt.resolve_test_cmd(data, proj, ["python", "-m", "pytest", "-q"])
    assert "/drone setup" in str(exc.value)


@posix
def test_resolve_maps_every_python_spelling_to_the_runtime(tmp_path, no_host):
    data, proj = _dirs(tmp_path)
    st = _real_runtime(data)
    for first in ("python", "python3", "python3.12", "python3.13", "py",
                  "/home/someone/.venv/bin/python", "/usr/bin/python3.12"):
        out, kind, binds = rt.resolve_test_cmd(data, proj, [first, "-m", "pytest"])
        assert out == [st["exe"], "-m", "pytest"], first
        assert kind == "runtime", first
        assert str(Path(st["exe"]).parents[2]) in binds, first


@posix
def test_resolve_prefers_the_project_venv_built_from_the_runtime(tmp_path, no_host):
    data, proj = _dirs(tmp_path)
    _real_runtime(data)
    venv = rt.venv_dir(data, proj)
    py = venv / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text("#!/bin/sh\n"); py.chmod(0o755)
    out, kind, binds = rt.resolve_test_cmd(data, proj, ["/elsewhere/bin/python3", "t.py"])
    assert out == [str(py), "t.py"] and kind == "venv" and str(venv) in binds


# ── dispatch ───────────────────────────────────────────────────────────────

def test_dispatch_without_runtime_refuses_and_runs_nothing(env, tmp_path, no_host):  # noqa: F811
    data, seen = env
    ds.qualify(trial=False)
    out = ds.dispatch({"path": str(_proj(tmp_path)), "task": "Make add add.",
                       "test_cmd": ["python", "check_calc.py"], "protected": ["check_calc.py"]})
    assert out.startswith("Dispatch refused"), out
    assert "/drone setup" in out
    assert not any("argv" in s for s in seen), seen


@posix
@pytest.mark.parametrize("cmd", [["make", "test"], ["npm", "test"], ["pytest", "-q"],
                                 ["/home/someone/.venv/bin/pytest", "-q"], ["sh", "-c", "python t.py"]])
def test_dispatch_refuses_a_foreign_start(env, tmp_path, no_host, cmd):  # noqa: F811
    data, seen = env
    _real_runtime(data)
    ds.qualify(trial=False)
    out = ds.dispatch({"path": str(_proj(tmp_path)), "task": "x", "test_cmd": cmd,
                       "protected": ["check_calc.py"]})
    assert out.startswith("Dispatch refused"), out
    assert "python -m" in out
    assert not any("argv" in s for s in seen), seen


@posix
def test_dispatch_refuses_host_environments_as_binds(env, tmp_path, no_host):  # noqa: F811
    data, seen = env
    _real_runtime(data)
    ds.qualify(trial=False)
    venv = tmp_path / "hostvenv"; venv.mkdir(); (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
    conda = tmp_path / "conda"; (conda / "conda-meta").mkdir(parents=True)
    base = {"path": str(_proj(tmp_path)), "task": "x", "test_cmd": ["python", "check_calc.py"],
            "protected": ["check_calc.py"]}
    for bind in (venv, conda):
        out = ds.dispatch({**base, "ro_binds": [str(bind)]})
        assert out.startswith("Dispatch refused"), (bind, out)
    assert not any("argv" in s for s in seen), seen


@posix
def test_the_ledger_names_the_python_a_job_ran_on(env, tmp_path, no_host):  # noqa: F811
    data, seen = env
    st = _real_runtime(data)
    ds.qualify(trial=False)
    out = ds.dispatch({"path": str(_proj(tmp_path)), "task": "Make add add.",
                       "test_cmd": ["python", "check_calc.py"], "protected": ["check_calc.py"]})
    assert out.startswith("Drone verdict:"), out
    events = [json.loads(line) for line in
              (data / "drone" / "ledger.jsonl").read_text(encoding="utf-8").splitlines()]
    start = [e for e in events if e.get("event") == "start"][-1]
    assert start["runtime"] == st["version"]
    assert start["interpreter"] == st["exe"]
    marker = json.loads(rt._marker_path(data, st["version"]).read_text(encoding="utf-8"))
    assert start["pin"] == marker["sha256"] and len(start["pin"]) == 64


# ── qualification and the sandbox probe ────────────────────────────────────

def test_no_runtime_means_not_qualified(env, no_host):  # noqa: F811
    data, seen = env
    report = ds.qualify(trial=True)
    assert report["ok"] is False, report
    assert report["trial"] != "pass"
    assert "/drone setup" in report.get("remedy", ""), report
    assert not any("argv" in s for s in seen), seen


def test_probe_without_runtime_never_borrows_the_host(tmp_path, monkeypatch, no_host):
    data = tmp_path / "data"; data.mkdir()
    called = []
    monkeypatch.setattr(drone_setup, "sandbox_policy",
                        lambda p: {"available": True, "kind": "bwrap", "reason": "", "remedy": ""})
    monkeypatch.setattr(drone_room, "probe_sandbox", lambda *a, **k: called.append(k) or {"ok": True})
    monkeypatch.setattr(ds, "_probe_cache", None)
    ds.configure(data, lambda s: None, platform="linux", home=str(tmp_path / "home"))
    try:
        sb = ds._sandbox()
    finally:
        ds.configure(None, lambda s: None)
        monkeypatch.setattr(ds, "_probe_cache", None)
    assert sb["available"] is False, sb
    assert "/drone setup" in (sb.get("remedy", "") + sb.get("reason", ""))
    assert called == []
