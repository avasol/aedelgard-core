"""SPEC_runtime §4 + §5 — the drone uses the runtime; /runtime command. Planner-written."""
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import httpx
import pytest

from harness import commands as cm
from harness import drone_room
from harness import drone_service as ds
from harness import drone_setup
from harness import runtime as rt

sys.path.insert(0, str(Path(__file__).parent))
from test_drone_service import Provider, _proj  # noqa: E402

KEY = rt.platform_key()


def _real_runtime(data):
    """A 'runtime' whose python3 execs the test interpreter, so jobs really run."""
    script = f"#!/bin/sh\nexec {sys.executable} \"$@\"\n".encode()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("python/bin/python3"); info.size = len(script); info.mode = 0o755
        tf.addfile(info, io.BytesIO(script))
    blob = buf.getvalue()
    pins = {"version": "3.13.16+t", "platforms": {KEY: {"url": "https://x/y.tar.gz",
            "sha256": hashlib.sha256(blob).hexdigest(), "size": len(blob), "exe": "python/bin/python3"}}}
    return rt.install(data, fetch=lambda u: blob, pins=pins, key=KEY)


@pytest.fixture()
def env(tmp_path):
    seen = []

    def factory(kind, home, ro_binds, forbidden):
        seen.append({"ro_binds": list(ro_binds), "forbidden": list(forbidden)})
        def run(argv, wd):
            seen[-1]["argv"] = list(argv)
            r = subprocess.run(argv, cwd=wd, capture_output=True, text=True, timeout=60)
            return r.returncode, r.stdout + r.stderr
        return run
    data = tmp_path / "data"; data.mkdir()
    ds.configure(data, lambda s: {"key": "K", "base_url": None}, platform="linux",
                 home=str(tmp_path / "home"), transport=httpx.MockTransport(Provider()),
                 sandbox_override={"available": True, "kind": "bwrap", "reason": "", "remedy": ""},
                 runner_factory=factory)
    drone_setup.QualificationStore(data / "drone_state.json").select("openai", "m1")
    yield data, seen
    ds.configure(None, lambda s: None)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shim runtime")
def test_dispatch_runs_python_through_the_runtime(env, tmp_path):
    data, seen = env
    st = _real_runtime(data)
    ds.qualify(trial=False)
    out = ds.dispatch({"path": str(_proj(tmp_path)), "task": "Make add add.",
                       "test_cmd": ["python", "check_calc.py"], "protected": ["check_calc.py"]})
    assert "pass" in out and "(Python: runtime)" in out.splitlines()[0]
    job = seen[-1]
    assert job["argv"][0] == st["exe"]
    root = str(Path(st["exe"]).parents[2])
    assert root in job["ro_binds"]
    assert not any(Path(f).name in ("runtime", "venvs") for f in job["forbidden"])
    assert any(Path(f).name == "drone_state.json" for f in job["forbidden"])


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shim runtime")
def test_trial_runs_on_the_runtime_without_python3_on_path(env, monkeypatch):
    data, seen = env
    st = _real_runtime(data)
    real_which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: None if n.startswith("python") else real_which(n, *a, **k))
    report = ds.qualify(trial=True)
    assert report["trial"] == "pass", report
    assert seen[-1]["argv"][0] == st["exe"]


def test_probe_gets_the_runtime_interpreter(tmp_path, monkeypatch):
    data = tmp_path / "data"; data.mkdir()
    ds.configure(data, lambda s: None, platform="linux", home=str(tmp_path / "home"))
    monkeypatch.setattr(ds, "_probe_cache", None)
    monkeypatch.setattr(drone_setup, "sandbox_policy", lambda p: {"available": True, "kind": "bwrap"})
    monkeypatch.setattr(rt, "interpreter", lambda d: "/rt/3.13/python/bin/python3")
    got = {}
    def probe(kind, home, **kw):
        got.update(kw); return {"ok": True}
    monkeypatch.setattr(drone_room, "probe_sandbox", probe)
    try:
        ds._sandbox()
        assert got["interpreter"] == "/rt/3.13/python/bin/python3"
        assert "/rt/3.13" in got["ro_binds"]
    finally:
        ds.configure(None, None)


def test_probe_sandbox_uses_the_given_interpreter(tmp_path):
    seen = []
    def run(argv, **kw):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 1, "", "")
    drone_room.probe_sandbox("bwrap", str(tmp_path / "home"), run=run,
                             interpreter="/rt/py/bin/python3", ro_binds=["/rt/py"])
    argv = seen[0]
    assert "/rt/py/bin/python3" in argv and "/usr/bin/python3" not in argv
    i = argv.index("/rt/py")
    assert argv[i - 1] == "--ro-bind"


# ── /runtime ───────────────────────────────────────────────────────────────

class Ctx:
    def __init__(self, st=None, fail=None):
        self.st = st or {"installed": False, "supported": True, "pinned_version": "3.13.16+x",
                         "version": None, "path": None, "platform": "linux-x86_64", "current": False}
        self.fail, self.calls = fail, []
    def runtime_status(self): return self.st
    def runtime_install(self):
        self.calls.append("install")
        if self.fail: raise rt.RuntimeRefusal(self.fail)
        return {**self.st, "installed": True, "version": "3.13.16+x", "current": True, "path": "/d/runtime/3.13.16+x"}
    def runtime_remove(self): self.calls.append("remove"); return {"removed": True}
    def runtime_venv(self, path):
        self.calls.append(("venv", path))
        return {"path": "/d/venvs/ab", "created": True, "installed": True, "hashed": False, "file": path + "/requirements.txt"}


def test_runtime_is_registered_after_drone():
    names = [c.name for c in cm.registry()]
    assert names.index("runtime") == names.index("drone") + 1


def test_runtime_status_install_remove_venv():
    c = Ctx()
    t = cm.run("runtime", "", c)["text"]
    assert "not installed" in t.lower() and "3.13.16+x" in t and "/runtime install" in t
    t = cm.run("runtime", "install", c)["text"]
    assert c.calls == ["install"] and "3.13.16+x" in t
    t = cm.run("runtime", "venv /home/u/proj", c)["text"]
    assert ("venv", "/home/u/proj") in c.calls and "hash" in t.lower()
    t = cm.run("runtime", "remove", c)["text"]
    assert "remove" in c.calls


def test_runtime_refusal_text_is_shown():
    t = cm.run("runtime", "install", Ctx(fail="No checked Python for linux-riscv64 yet."))["text"]
    assert "No checked Python for linux-riscv64 yet." in t


def test_runtime_venv_needs_a_path():
    c = Ctx()
    t = cm.run("runtime", "venv", c)["text"]
    assert c.calls == [] and "/runtime venv" in t


def test_drone_setup_offers_the_runtime():
    class D(Ctx):
        def current_drone(self): return ("openai", "m1")
        def drone_qualify(self): return {"ok": True, "failed": None, "remedy": "", "trial": "pass",
                                         "checks": [{"name": "key_present", "status": "ok"}]}
    t = cm.run("drone", "setup", D())["text"]
    assert "/runtime install" in t
    inst = D(st={"installed": True, "supported": True, "current": True, "version": "3", "pinned_version": "3",
                 "path": "/x", "platform": "linux-x86_64"})
    assert "/runtime install" not in cm.run("drone", "setup", inst)["text"]


def test_venv_reply_says_what_happened_to_the_packages():
    class V(Ctx):
        def __init__(self, res): super().__init__(); self.res = res
        def runtime_venv(self, path): return self.res
    t = cm.run("runtime", "venv /p", V({"path": "/d/v", "created": True, "installed": False,
                                       "reason": "no requirements file"}))["text"]
    assert "no requirements file" in t.lower()
    t = cm.run("runtime", "venv /p", V({"path": "/d/v", "created": True, "installed": True, "hashed": True,
                                       "file": "/p/requirements.lock"}))["text"]
    assert "requirements.lock" in t and "hash-checked" in t
    t = cm.run("runtime", "venv /p", V({"path": "/d/v", "created": True, "installed": False, "hashed": False,
                                       "file": "/p/requirements.txt", "output_tail": "x\nERROR: No matching distribution"}))["text"]
    assert "failed" in t.lower() and "ERROR: No matching distribution" in t


def test_runtime_remove_also_removes_venvs(tmp_path):
    from harness import runtime as r
    (tmp_path / "runtime" / "v").mkdir(parents=True); (tmp_path / "venvs" / "ab").mkdir(parents=True)
    (tmp_path / "palace").mkdir()
    r.remove(tmp_path)
    assert not (tmp_path / "runtime").exists() and not (tmp_path / "venvs").exists()
    assert (tmp_path / "palace").exists()


def test_setup_installs_the_runtime_when_missing(env, monkeypatch):
    data, seen = env
    monkeypatch.setitem(ds._config, "auto_runtime", True)
    calls = []
    monkeypatch.setattr(rt, "status", lambda *a, **k: {"installed": False, "supported": True})
    def fake_install(d, *a, **k):
        calls.append(str(d)); raise rt.RuntimeRefusal("offline")
    monkeypatch.setattr(rt, "install", fake_install)
    report = ds.qualify(trial=False)
    assert calls == [str(data)]
    chk = {c["name"]: c for c in report["checks"]}
    assert chk["runtime"]["status"] == "warn" and "offline" in chk["runtime"].get("detail", "") + chk["runtime"].get("remedy", "")


def test_setup_does_not_reinstall(env, monkeypatch):
    data, seen = env
    monkeypatch.setitem(ds._config, "auto_runtime", True)
    monkeypatch.setattr(rt, "status", lambda *a, **k: {"installed": True, "supported": True})
    monkeypatch.setattr(rt, "install", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no")))
    report = ds.qualify(trial=False)
    assert {c["name"]: c for c in report["checks"]}["runtime"]["status"] == "ok"


def test_setup_never_downloads_unless_configured(env, monkeypatch):
    data, seen = env
    monkeypatch.setattr(rt, "install", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no")))
    report = ds.qualify(trial=False)
    assert "runtime" not in {c["name"] for c in report["checks"]}
