"""SPEC_drone.md slice 4 — the Windows AppContainer sandbox (pure parts; the Win32
backend is faked so this runs on every platform). The live proof is
tests/test_drone_win_live.py on real Windows."""
import json

import pytest

from harness import drone_room as dr
from harness import drone_setup as ds
from harness import drone_win as dw

HOME = "C:\\Users\\u"
WD = "C:\\Users\\u\\AppData\\Local\\Temp\\drone-job1"
PYDIR = "C:\\Users\\u\\AppData\\Local\\Programs\\Python\\Python313"
PYEXE = PYDIR + "\\python.exe"
SYSROOT = "C:\\Windows"
PF = "C:\\Program Files"


def _which(table):
    return lambda name: table.get(name)


def _plan(argv=("python", "-m", "pytest", "-q"), which=None, ro_binds=(), forbidden=(),
          read_text=None, timeout_s=30):
    return dw.plan(WD, list(argv), HOME, timeout_s, ro_binds=ro_binds, forbidden=forbidden,
                   which=which or _which({"python": PYEXE}), system_root=SYSROOT,
                   program_files=PF, read_text=read_text or (lambda p: None))


def _grants(p):
    return {(g["path"].lower(), g["access"]) for g in p["grants"]}


# ── the plan ───────────────────────────────────────────────────────────────

def test_plan_resolves_interpreter_and_grants_workspace_full():
    p = _plan()
    assert p["argv"] == [PYEXE, "-m", "pytest", "-q"]
    assert p["grants"][0] == {"path": WD, "access": "full"}
    assert (PYDIR.lower(), "read") in _grants(p)
    assert p["profile"] == dw.PROFILE_NAME == "Aedelgard.Drone"


def test_plan_never_carries_a_capability():
    assert _plan()["capabilities"] == []


def test_plan_limits():
    p = _plan(timeout_s=77)
    assert p["limits"] == {"timeout_s": 77, "max_processes": 64, "max_memory_mb": 2048}


def test_plan_environment_is_clean_and_points_home_into_the_workspace():
    p = _plan()
    env = p["env"]
    assert set(env) == {"SystemRoot", "PATH", "USERPROFILE", "HOME", "TEMP", "TMP",
                        "LOCALAPPDATA", "PYTHONDONTWRITEBYTECODE", "PYTHONUTF8",
                        "PYTHONPATH", "AEDELGARD_DEVNULL"}
    assert env["SystemRoot"] == SYSROOT
    assert env["USERPROFILE"] == env["HOME"] == WD + "\\.home"
    assert env["TEMP"] == env["TMP"] == WD + "\\.tmp"
    assert env["PATH"].split(";") == [PYDIR, SYSROOT + "\\System32", SYSROOT]
    assert env["PYTHONDONTWRITEBYTECODE"] == "1" and env["PYTHONUTF8"] == "1"


def test_plan_skips_grants_already_readable_by_all_app_packages():
    exe = PF + "\\Python313\\python.exe"
    p = _plan(which=_which({"python": exe}))
    assert p["argv"][0] == exe
    assert all(not g["path"].lower().startswith(PF.lower()) for g in p["grants"])
    p = _plan(argv=(SYSROOT + "\\System32\\cmd.exe", "/c", "echo"),
              which=_which({}))
    assert [g["path"] for g in p["grants"] if g["access"] != "attrs"] == [WD]


def test_plan_follows_a_venv_to_its_base_interpreter():
    venv = "C:\\Users\\u\\proj-venv"
    exe = venv + "\\Scripts\\python.exe"

    def read_text(path):
        if path.lower() == (venv + "\\pyvenv.cfg").lower():
            return f"home = {PYDIR}\ninclude-system-site-packages = false\n"
        return None
    p = _plan(which=_which({"python": exe}), read_text=read_text)
    g = _grants(p)
    assert (venv.lower() + "\\scripts", "read") in g
    assert (venv.lower(), "read") in g
    assert (PYDIR.lower(), "read") in g


def test_absolute_argv0_is_used_as_is():
    p = _plan(argv=(PYEXE, "-V"), which=_which({}))
    assert p["argv"][0] == PYEXE


def test_store_python_is_refused_with_a_remedy():
    exe = "C:\\Users\\u\\AppData\\Local\\Microsoft\\WindowsApps\\python.exe"
    with pytest.raises(dw.Refusal) as e:
        _plan(which=_which({"python": exe}))
    assert "python.org" in str(e.value)


def test_missing_interpreter_is_refused():
    with pytest.raises(dw.Refusal):
        _plan(which=_which({}))


def test_ro_binds_are_read_only_and_checked():
    lib = "C:\\Users\\u\\libs\\shared"
    p = _plan(ro_binds=[lib])
    assert (lib.lower(), "read") in _grants(p)
    for bad in ("relative\\path", "C:\\", HOME, "c:\\users\\U"):
        with pytest.raises(dw.Refusal):
            _plan(ro_binds=[bad])
    data_root = "C:\\Users\\u\\AppData\\Local\\Aedelgard"
    for bad in (data_root, data_root + "\\palace", "C:\\Users\\u\\AppData\\Local"):
        with pytest.raises(dw.Refusal):
            _plan(ro_binds=[bad], forbidden=[data_root])


def test_interpreter_inside_a_forbidden_path_is_refused():
    data_root = "C:\\Users\\u\\AppData\\Local\\Programs"
    with pytest.raises(dw.Refusal):
        _plan(forbidden=[data_root])


# ── the ledger ─────────────────────────────────────────────────────────────

def test_ledger_records_sweeps_and_keeps_failed_revokes(tmp_path):
    led = dw.GrantLedger(str(tmp_path / "drone_grants.json"))
    assert led.pending() == []
    led.record("S-1-15-2-1", [{"path": "C:\\a", "access": "full"},
                              {"path": "C:\\b", "access": "read"}])
    assert json.loads((tmp_path / "drone_grants.json").read_text())
    assert {e["path"] for e in led.pending()} == {"C:\\a", "C:\\b"}

    def revoke(sid, path, access=None):
        if path == "C:\\b":
            raise OSError("access denied")
    assert led.sweep(revoke) == 1
    assert [e["path"] for e in led.pending()] == ["C:\\b"]
    assert led.sweep(lambda sid, path, access=None: None) == 1
    assert led.pending() == []


def test_ledger_survives_a_corrupt_file(tmp_path):
    f = tmp_path / "drone_grants.json"
    f.write_text("{not json")
    assert dw.GrantLedger(str(f)).pending() == []


# ── run, with the Win32 backend faked ──────────────────────────────────────

class FakeApi:
    def __init__(self, rc=0, out="ok", spawn_error=None):
        self.calls, self.grants = [], set()
        self.rc, self.out, self.spawn_error = rc, out, spawn_error

    def ensure_profile(self, name):
        self.calls.append(("profile", name))
        return "S-1-15-2-42"

    def grant(self, sid, path, access):
        self.calls.append(("grant", path, access))
        self.grants.add(path)

    def revoke(self, sid, path, access=None):   # slice 4b.2: access is passed through
        self.calls.append(("revoke", path))
        self.grants.discard(path)

    def has_grant(self, sid, path):
        return path in self.grants

    def spawn(self, argv, cwd, env, sid, limits, capabilities):
        self.calls.append(("spawn", list(argv), cwd, sid, capabilities))
        self.seen_grants = set(self.grants)
        if self.spawn_error:
            raise self.spawn_error
        return self.rc, self.out


def test_run_grants_spawns_then_revokes_everything(tmp_path):
    api, led = FakeApi(rc=3, out="F"), dw.GrantLedger(str(tmp_path / "g.json"))
    p = _plan()
    assert dw.run(p, led, api) == (3, "F")
    kinds = [c[0] for c in api.calls]
    assert kinds[0] == "profile" and kinds.index("spawn") > max(
        i for i, k in enumerate(kinds) if k == "grant")
    assert api.seen_grants == {g["path"] for g in p["grants"]}
    assert api.grants == set() and led.pending() == []
    spawn = [c for c in api.calls if c[0] == "spawn"][0]
    assert spawn[1] == p["argv"] and spawn[2] == WD and spawn[4] == []


def test_run_revokes_even_when_spawn_fails(tmp_path):
    api = FakeApi(spawn_error=OSError("CreateProcessW failed"))
    led = dw.GrantLedger(str(tmp_path / "g.json"))
    rc, out = dw.run(_plan(), led, api)
    assert rc != 0 and "CreateProcessW failed" in out
    assert api.grants == set() and led.pending() == []


def test_run_sweeps_a_crashed_job_first(tmp_path):
    led = dw.GrantLedger(str(tmp_path / "g.json"))
    led.record("S-1-15-2-42", [{"path": "C:\\old\\wd", "access": "full"}])
    api = FakeApi()
    api.grants.add("C:\\old\\wd")
    dw.run(_plan(), led, api)
    assert ("revoke", "C:\\old\\wd") in api.calls
    assert api.calls.index(("revoke", "C:\\old\\wd")) < [c[0] for c in api.calls].index("spawn")
    assert led.pending() == []


def test_run_refuses_a_plan_with_capabilities(tmp_path):
    p = _plan()
    p["capabilities"] = ["S-1-15-3-1"]          # internetClient
    api = FakeApi()
    with pytest.raises(dw.Refusal):
        dw.run(p, dw.GrantLedger(str(tmp_path / "g.json")), api)
    assert not any(c[0] == "spawn" for c in api.calls)


def test_default_api_refuses_off_windows(monkeypatch):
    monkeypatch.setattr(dw.sys, "platform", "linux")
    with pytest.raises(dw.Refusal):
        dw.default_api()
    assert dw.appcontainer_supported() is False


# ── wiring ─────────────────────────────────────────────────────────────────

def test_policy_offers_appcontainer_on_windows_when_supported():
    p = ds.sandbox_policy("win32", which=lambda n: None, exists=lambda p: False,
                          appcontainer=lambda: True)
    assert p == {"available": True, "kind": "appcontainer", "reason": "", "remedy": ""}
    p = ds.sandbox_policy("win32", which=lambda n: None, exists=lambda p: False,
                          appcontainer=lambda: False)
    assert p["available"] is False and p["reason"] == "no_sandbox_windows"
    assert "Windows 10" in p["remedy"]


def test_cygwin_stays_refused():
    p = ds.sandbox_policy("cygwin", which=lambda n: "/x", exists=lambda p: True,
                          appcontainer=lambda: True)
    assert p["available"] is False and p["kind"] is None


def test_appcontainer_has_no_argv_form(tmp_path):
    with pytest.raises(dr.DroneRefusal):
        dr.sandbox_argv("appcontainer", tmp_path, ["python"], home="/h", timeout_s=5)


def test_make_runner_appcontainer_uses_drone_win(tmp_path, monkeypatch):
    api = FakeApi(rc=0, out="passed")
    run = dr.make_runner("appcontainer", HOME, timeout_s=30,
                         ledger_path=str(tmp_path / "g.json"), api=api,
                         which=_which({"python": PYEXE}))
    code, out = run(["python", "-m", "pytest"], WD)
    assert (code, out) == (0, "passed")
    spawn = [c for c in api.calls if c[0] == "spawn"][0]
    assert spawn[1][0] == PYEXE and api.grants == set()


def test_make_runner_turns_a_refusal_into_a_failed_run(tmp_path):
    run = dr.make_runner("appcontainer", HOME, timeout_s=30,
                         ledger_path=str(tmp_path / "g.json"), api=FakeApi(),
                         which=_which({}))
    code, out = run(["python", "-V"], WD)
    assert code != 0 and out


def test_probe_appcontainer_requires_write_nonet_and_nohome(tmp_path):
    class ProbeApi(FakeApi):
        def __init__(self, out):
            super().__init__()
            self.probe_out = out

        def spawn(self, argv, cwd, env, sid, limits, capabilities):
            import os
            open(os.path.join(cwd, "w"), "w").write("x")
            return 0, self.probe_out
    w = _which({"python": PYEXE})
    ok = dr.probe_sandbox("appcontainer", str(tmp_path / "home"), api=ProbeApi("NONET\nNOHOME\n"),
                          which=w, ledger_path=str(tmp_path / "g.json"))
    assert ok["ok"] is True
    for out in ("NET\nNOHOME\n", "NONET\nHOME 3\n"):
        bad = dr.probe_sandbox("appcontainer", str(tmp_path / "home"), api=ProbeApi(out),
                               which=w, ledger_path=str(tmp_path / "g.json"))
        assert bad["ok"] is False and "python.org" in bad["remedy"]


# ── review findings (slice 4, round 2) ─────────────────────────────────────

def test_a_failing_grant_is_a_failed_run_and_nothing_stays_granted(tmp_path):
    class GrantFails(FakeApi):
        def grant(self, sid, path, access):
            if access == "read":
                raise OSError("SetNamedSecurityInfoW failed")
            super().grant(sid, path, access)
    api, led = GrantFails(), dw.GrantLedger(str(tmp_path / "g.json"))
    rc, out = dw.run(_plan(), led, api)
    assert rc != 0 and "SetNamedSecurityInfoW failed" in out
    assert not any(c[0] == "spawn" for c in api.calls)
    assert api.grants == set() and led.pending() == []


def test_sandbox_runs_are_serialised(tmp_path):
    """Two jobs share one profile and one ledger: a second run's sweep must never
    revoke the first run's live grants, so runs take turns."""
    import threading
    import time as _t
    state = {"live": 0, "max": 0}
    lock = threading.Lock()

    class Slow(FakeApi):
        def spawn(self, *a, **k):
            with lock:
                state["live"] += 1
                state["max"] = max(state["max"], state["live"])
            _t.sleep(0.2)
            with lock:
                state["live"] -= 1
            return 0, "ok"
    api, led = Slow(), dw.GrantLedger(str(tmp_path / "g.json"))
    ts = [threading.Thread(target=dw.run, args=(_plan(), led, api)) for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert state["max"] == 1


def test_win32_backend_is_real_and_shaped_as_specified():
    import inspect
    src = inspect.getsource(dw.Win32Api)
    assert "NotImplementedError" not in src
    for needle in ("CreateAppContainerProfile", "DeriveAppContainerSidFromAppContainerName",
                   "SetEntriesInAclW", "SetNamedSecurityInfoW", "GetNamedSecurityInfoW",
                   "UpdateProcThreadAttribute", "AssignProcessToJobObject",
                   "SetInformationJobObject", "TerminateJobObject", "ResumeThread",
                   "CreateProcessW"):
        assert needle in src, needle
    assert "internetClient" not in src


def test_win32_spawn_refuses_capabilities_without_touching_windows():
    with pytest.raises(dw.Refusal):
        dw.Win32Api().spawn(["x"], "C:\\wd", {}, "S-1-15-2-1", {"timeout_s": 1,
                            "max_processes": 1, "max_memory_mb": 1}, ["S-1-15-3-1"])


# ── live findings (slice 4, round 3: real Windows Server 2022) ─────────────

def test_plan_carries_the_real_localappdata():
    """CreateProcessW fails with error 203 for an AppContainer when the block has no
    LOCALAPPDATA; Windows then points TEMP/TMP/LOCALAPPDATA at the container's own
    AC folder, which only the container can read."""
    p = dw.plan(WD, ["python"], HOME, 30, which=_which({"python": PYEXE}),
                system_root=SYSROOT, program_files=PF, read_text=lambda p: None,
                local_appdata="C:\\Users\\u\\AppData\\Local")
    assert p["env"]["LOCALAPPDATA"] == "C:\\Users\\u\\AppData\\Local"
    import os
    p = _plan()
    assert p["env"]["LOCALAPPDATA"] == os.environ.get("LOCALAPPDATA", HOME + "\\AppData\\Local")


def test_win32_backend_imports_wintypes_explicitly():
    """'import ctypes' does not import ctypes.wintypes; on a clean interpreter the
    first ensure_profile raised AttributeError."""
    import inspect
    for name, fn in inspect.getmembers(dw.Win32Api, inspect.isfunction):
        body = inspect.getsource(fn)
        if "ctypes.wintypes" in body or "wintypes." in body:
            assert ("import ctypes.wintypes" in body
                    or "from ctypes import wintypes" in body), name


# ── live findings (slice 4, round 4: pytest inside the container) ──────────

def test_ancestors_of_the_workspace_inside_home_get_attribute_reads_only():
    """pytest stats every parent of its rootdir; an AppContainer cannot stat
    C:\\Users\\u\\AppData\\Local\\Temp without FILE_READ_ATTRIBUTES on it."""
    p = _plan()
    attrs = [g["path"].lower() for g in p["grants"] if g["access"] == "attrs"]
    assert attrs == [x.lower() for x in (
        HOME + "\\AppData\\Local\\Temp", HOME + "\\AppData\\Local",
        HOME + "\\AppData", HOME)]
    assert p["grants"][0] == {"path": WD, "access": "full"}


def test_no_attribute_grants_outside_home():
    p = dw.plan("D:\\work\\drone-job1", ["python"], HOME, 30,
                which=_which({"python": PYEXE}), system_root=SYSROOT, program_files=PF,
                read_text=lambda p: None)
    assert [g for g in p["grants"] if g["access"] == "attrs"] == []


def test_devnull_shim_is_planned():
    """\\Device\\Null grants nothing to ALL APPLICATION PACKAGES, so open(os.devnull)
    is access-denied inside the container; a sitecustomize points os.devnull at an
    empty file in the workspace."""
    env = _plan()["env"]
    assert env["PYTHONPATH"] == WD + "\\.drone_site"
    assert env["AEDELGARD_DEVNULL"] == WD + "\\.tmp\\devnull"
    assert "os.devnull" in dw.SITECUSTOMIZE and "AEDELGARD_DEVNULL" in dw.SITECUSTOMIZE
    ns = {}
    import os as _os
    old = _os.devnull
    try:
        _os.environ["AEDELGARD_DEVNULL"] = "X:\\devnull"
        exec(compile(dw.SITECUSTOMIZE, "sitecustomize.py", "exec"), ns)
        assert _os.devnull == "X:\\devnull"
    finally:
        _os.devnull = old
        _os.environ.pop("AEDELGARD_DEVNULL", None)


def test_attrs_access_is_known_to_the_backend():
    src = __import__("inspect").getsource(dw.Win32Api.grant)
    assert "attrs" in src and "0x00100080" in src.lower()


def test_drone_site_never_shows_in_the_patch(tmp_path):
    src, wd = tmp_path / "src", tmp_path / "wd"
    src.mkdir(); (src / "a.py").write_text("x = 1\n")
    dr.prepare_workspace(src, wd)
    (wd / ".drone_site").mkdir(); (wd / ".drone_site" / "sitecustomize.py").write_text("#\n")
    assert dr.changes(src, wd)["added"] == []
