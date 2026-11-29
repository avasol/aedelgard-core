"""A project venv must see the drone tools the runtime already carries.

The wound (2026-10-15 .. 2026-11-06, repeatedly): the pinned runtime is
installed WITH the seeded drone tools (pytest + deps, SPEC_runtime_seed §1),
but ensure_venv built every project venv with a bare `python -m venv`, so
`include-system-site-packages = false` hid them. A fresh worktree's venv had
no pytest; the drone could never run its contract and worked blind until a
human pip-installed pytest by hand.

The cure: project venvs are created with `--system-site-packages`, so the
runtime's pinned, hash-verified tools are importable from the first second,
offline. Packages the project installs into its own venv still win.
An existing venv built the old way is HEALED on reuse: its pyvenv.cfg flag is
set to true in place (no rebuild, the project's installed packages survive).
"""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import runtime as rt  # noqa: E402


def _fake_runtime(monkeypatch, tmp_path, exe):
    vdir = tmp_path / "runtime" / "3.13.16+test"
    vdir.mkdir(parents=True)
    monkeypatch.setattr(rt, "interpreter", lambda data_root: str(exe))
    monkeypatch.setattr(rt, "version_dir", lambda data_root: vdir)
    return vdir


def _recording_run(calls):
    def run(argv, **kw):
        calls.append(list(argv))
        d = Path(argv[-1])
        (d / "bin").mkdir(parents=True, exist_ok=True)
        flag = "true" if "--system-site-packages" in argv else "false"
        (d / "pyvenv.cfg").write_text(
            f"home = {Path(argv[0]).parent}\ninclude-system-site-packages = {flag}\nversion = 3.13.16\n")
        (d / "bin" / "python").write_text("")

        class P:
            returncode = 0
            stdout = ""
            stderr = ""
        return P()
    return run


def test_a_new_venv_is_created_with_system_site_packages(monkeypatch, tmp_path):
    exe = tmp_path / "py" / "bin" / "python3"
    _fake_runtime(monkeypatch, tmp_path, exe)
    proj = tmp_path / "proj"
    proj.mkdir()
    calls = []
    out = rt.ensure_venv(tmp_path / "data", proj, run=_recording_run(calls))
    assert out["created"] is True
    assert calls[-1][:3] == [str(exe), "-m", "venv"]
    assert "--system-site-packages" in calls[-1]
    assert calls[-1][-1] == out["path"]


def test_an_old_venv_is_healed_in_place_on_reuse(monkeypatch, tmp_path):
    exe = tmp_path / "py" / "bin" / "python3"
    _fake_runtime(monkeypatch, tmp_path, exe)
    proj = tmp_path / "proj"
    proj.mkdir()
    venv = rt.venv_dir(tmp_path / "data", proj)
    (venv / "bin").mkdir(parents=True)
    (venv / "lib" / "site-packages" / "projdep").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text(
        f"home = {exe.parent}\ninclude-system-site-packages = false\nversion = 3.13.16\n")
    calls = []
    out = rt.ensure_venv(tmp_path / "data", proj, run=_recording_run(calls))
    assert out["created"] is False
    assert calls == [], "healing must not rebuild the venv"
    assert out.get("healed") is True
    cfg = (venv / "pyvenv.cfg").read_text()
    assert "include-system-site-packages = true" in cfg
    assert "include-system-site-packages = false" not in cfg
    assert f"home = {exe.parent}" in cfg and "version = 3.13.16" in cfg
    assert (venv / "lib" / "site-packages" / "projdep").is_dir(), "the project's packages survive"


def test_a_healthy_venv_is_left_alone(monkeypatch, tmp_path):
    exe = tmp_path / "py" / "bin" / "python3"
    _fake_runtime(monkeypatch, tmp_path, exe)
    proj = tmp_path / "proj"
    proj.mkdir()
    calls = []
    rt.ensure_venv(tmp_path / "data", proj, run=_recording_run(calls))
    cfg_path = Path(rt.venv_dir(tmp_path / "data", proj)) / "pyvenv.cfg"
    before = cfg_path.read_text()
    out = rt.ensure_venv(tmp_path / "data", proj, run=_recording_run(calls))
    assert out["created"] is False and out.get("healed") is False
    assert len(calls) == 1
    assert cfg_path.read_text() == before


def test_real_venv_module_puts_the_base_site_packages_on_the_path(monkeypatch, tmp_path):
    """The REAL instrument (S006): the stdlib venv module, a real interpreter,
    a real child process. The new venv's sys.path must include the base
    interpreter's site-packages — that is where the runtime's seeded pytest lives."""
    base = getattr(sys, "_base_executable", None) or sys.executable
    _fake_runtime(monkeypatch, tmp_path, base)
    proj = tmp_path / "proj"
    proj.mkdir()
    out = rt.ensure_venv(tmp_path / "data", proj)  # real subprocess.run
    assert out["created"] is True
    probe = (
        "import json, sys, sysconfig;"
        "print(json.dumps({'path': sys.path}))"
    )
    child = subprocess.run([out["python"], "-c", probe], capture_output=True, text=True, timeout=60)
    assert child.returncode == 0, child.stderr
    child_path = [os.path.realpath(p) for p in json.loads(child.stdout)["path"] if p]
    base_purelib = subprocess.run(
        [base, "-c", "import sysconfig;print(sysconfig.get_paths()['purelib'])"],
        capture_output=True, text=True, timeout=60).stdout.strip()
    assert os.path.realpath(base_purelib) in child_path, (base_purelib, child_path)
