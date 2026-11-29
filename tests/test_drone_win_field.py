"""SPEC_drone.md slice 4b — field findings from a real Windows 11 body. Planner-written."""
import ntpath

import pytest

from harness import drone_room as dr
from harness import drone_win as dw

HOME = "C:\\Users\\u"
WD = "C:\\Users\\u\\AppData\\Local\\Temp\\drone-job1"
SYSROOT = "C:\\Windows"
PF = "C:\\Program Files"
BIN = "C:\\Users\\u\\AppData\\Local\\Python\\bin"
LAUNCHER = BIN + "\\python.exe"
CORE = "C:\\Users\\u\\AppData\\Local\\Python\\pythoncore-3.14-64"
REAL = CORE + "\\python.exe"


def _plan(exe=LAUNCHER, sidecar="..\\pythoncore-3.14-64\\python.exe\n", files=(REAL,),
          argv0="python"):
    def read_text(path):
        if path.lower() == (exe + ".__target__").lower():
            return sidecar
        return None
    known = {f.lower() for f in files}
    return dw.plan(WD, [argv0, "-m", "pytest"], HOME, 30, which=lambda n: exe,
                   system_root=SYSROOT, program_files=PF, read_text=read_text,
                   isfile=lambda p: ntpath.normpath(p).lower() in known)


def _grants(p):
    return {(g["path"].lower(), g["access"]) for g in p["grants"]}


# 4b.1 ─────────────────────────────────────────────────────────────────────

def test_launcher_is_resolved_to_the_real_interpreter():
    p = _plan()
    assert ntpath.normpath(p["argv"][0]).lower() == REAL.lower()
    g = _grants(p)
    assert (CORE.lower(), "read") in g
    assert all(path != BIN.lower() for path, _ in g)
    assert ntpath.normpath(p["env"]["PATH"].split(";")[0]).lower() == CORE.lower()


def test_absolute_sidecar_is_honoured():
    p = _plan(sidecar=REAL)
    assert ntpath.normpath(p["argv"][0]).lower() == REAL.lower()


def test_no_sidecar_keeps_todays_behaviour():
    exe = "C:\\Users\\u\\AppData\\Local\\Programs\\Python\\Python313\\python.exe"
    p = _plan(exe=exe, sidecar=None, files=(exe,))
    assert p["argv"][0] == exe


@pytest.mark.parametrize("sidecar,files", [
    ("..\\pythoncore-3.14-64\\python.exe", ()),            # points nowhere
    ("   \n", (REAL,)),                                     # empty
    ("..\\pythoncore-3.14-64\\evil.exe", (CORE + "\\evil.exe",)),  # not python.exe
])
def test_bad_sidecar_is_refused_naming_both_paths(sidecar, files):
    with pytest.raises(dw.Refusal) as e:
        _plan(sidecar=sidecar, files=files)
    msg = str(e.value)
    assert LAUNCHER.lower() in msg.lower()
    assert "__target__" in msg or "pythoncore" in msg.lower()


def test_py_launcher_with_a_sidecar_is_resolved():
    py = BIN + "\\py.exe"
    p = _plan(exe=py, argv0="py")
    assert ntpath.normpath(p["argv"][0]).lower() == REAL.lower()


def test_py_launcher_without_a_sidecar_is_refused():
    py = "C:\\Windows\\py.exe"
    with pytest.raises(dw.Refusal) as e:
        _plan(exe=py, sidecar=None, files=(py,), argv0="py")
    assert "python" in str(e.value) and "py" in str(e.value)


# 4b.2 ─────────────────────────────────────────────────────────────────────

class Api:
    def __init__(self):
        self.calls = []
    def ensure_profile(self, name): return "S-1-15-2-1"
    def grant(self, sid, path, access): self.calls.append(("grant", path, access))
    def revoke(self, sid, path, access=None): self.calls.append(("revoke", path, access))
    def spawn(self, argv, cwd, env, sid, limits, capabilities): return 0, "ok"


def test_ledger_keeps_access_and_sweep_passes_it(tmp_path):
    led = dw.GrantLedger(str(tmp_path / "g.json"))
    led.record("S", [{"path": "C:\\a", "access": "attrs"}, {"path": "C:\\b", "access": "full"}])
    assert {(e["path"], e["access"]) for e in led.pending()} == {("C:\\a", "attrs"), ("C:\\b", "full")}
    seen = []
    led.sweep(lambda sid, path, access=None: seen.append((path, access)))
    assert sorted(seen) == [("C:\\a", "attrs"), ("C:\\b", "full")]


def test_old_ledger_entries_without_access_revoke_the_safe_way(tmp_path):
    import json
    f = tmp_path / "g.json"
    f.write_text(json.dumps([{"sid": "S", "path": "C:\\old"}]))
    seen = []
    dw.GrantLedger(str(f)).sweep(lambda sid, path, access=None: seen.append((path, access)))
    assert seen == [("C:\\old", None)]


def test_run_revokes_attrs_as_attrs(tmp_path):
    api = Api()
    p = _plan()
    dw.run(p, dw.GrantLedger(str(tmp_path / "g.json")), api)
    revokes = {(c[1], c[2]) for c in api.calls if c[0] == "revoke"}
    for g in p["grants"]:
        assert (g["path"], g["access"]) in revokes


def test_backend_writes_attrs_without_propagation():
    import inspect
    src = inspect.getsource(dw.Win32Api)
    assert "SetFileSecurityW" in src
    assert "propagate" in inspect.signature(dw.Win32Api._set_ace).parameters
    assert "access" in inspect.signature(dw.Win32Api.revoke).parameters


# 4b.3 ─────────────────────────────────────────────────────────────────────

class ProbeApi(Api):
    def __init__(self, rc, out):
        super().__init__(); self.rc, self.out = rc, out
    def spawn(self, argv, cwd, env, sid, limits, capabilities):
        return self.rc, self.out


def test_failed_probe_names_what_the_sandbox_said(tmp_path):
    exe = "C:\\Users\\u\\AppData\\Local\\Programs\\Python\\Python313\\python.exe"
    out = "\n[ERROR] Failed to launch C:\\x\\python.exe: the install path could not be accessed (0x0005).\nmore\n"
    r = dr.probe_sandbox("appcontainer", str(tmp_path / "home"), api=ProbeApi(5, out),
                         which=lambda n: exe, ledger_path=str(tmp_path / "g.json"))
    assert r["ok"] is False
    assert "python.org" in r["remedy"]
    assert "Sandbox said: [ERROR] Failed to launch" in r["remedy"]
    assert "more" not in r["remedy"]


def test_a_refusal_shows_up_in_the_remedy(tmp_path):
    store = "C:\\Users\\u\\AppData\\Local\\Microsoft\\WindowsApps\\python.exe"
    r = dr.probe_sandbox("appcontainer", str(tmp_path / "home"), api=ProbeApi(0, ""),
                         which=lambda n: store, ledger_path=str(tmp_path / "g.json"))
    assert r["ok"] is False and "Sandbox said:" in r["remedy"]
    assert "Microsoft Store" in r["remedy"]


# 4b.4 ─────────────────────────────────────────────────────────────────────

def test_only_a_passing_probe_is_cached(tmp_path, monkeypatch):
    from harness import drone_service as svc
    from harness import drone_setup
    monkeypatch.setattr(svc, "_probe_cache", None)
    svc.configure(str(tmp_path), lambda s: None, platform="win32", home=str(tmp_path))
    monkeypatch.setattr(drone_setup, "sandbox_policy",
                        lambda plat: {"available": True, "kind": "appcontainer"})
    results = iter([{"ok": False, "remedy": "no"}, {"ok": True}, {"ok": False, "remedy": "x"}])
    calls = []
    def probe(kind, home, **kw):
        calls.append(kind); return next(results)
    monkeypatch.setattr(svc.drone_room, "probe_sandbox", probe)
    # ONE PYTHON: with no checked runtime nothing is probed at all, so this
    # probe-caching test needs one present (a stand-in; the probe is faked).
    monkeypatch.setattr(svc.runtime, "interpreter", lambda root: str(tmp_path / "py.exe"))
    monkeypatch.setattr(svc.runtime, "version_dir", lambda root: tmp_path)
    try:
        assert svc._sandbox()["available"] is False
        assert svc._sandbox()["available"] is True      # re-probed: PATH was fixed
        assert svc._sandbox()["available"] is True      # success is cached
        assert len(calls) == 2
    finally:
        svc.configure(None, None)
