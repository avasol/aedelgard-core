"""THE WORKER DRONE — slice 4: the Windows AppContainer sandbox (docs/SPEC_drone.md).

Pure planning and ledger logic (runs on every platform, using ``ntpath`` for all
Windows path handling). The real Win32 backend lives in ``Win32Api`` and uses
``ctypes`` only (no pywin32); the DLLs are loaded lazily inside methods so the
module still imports on Linux.
"""
from __future__ import annotations

import json
import ntpath
import os
import shutil
import sys
import threading

__all__ = [
    "PROFILE_NAME",
    "Refusal",
    "plan",
    "GrantLedger",
    "run",
    "appcontainer_supported",
    "default_api",
    "Win32Api",
]

PROFILE_NAME = "Aedelgard.Drone"

_STORE_MARKER = "\\windowsapps\\"

SITECUSTOMIZE = (
    'import os\n'
    '_d = os.environ.get("AEDELGARD_DEVNULL")\n'
    'if _d:\n'
    '    os.devnull = _d\n'
)


class Refusal(Exception):
    """The plan cannot be built or run safely."""


def _norm(p) -> str:
    return ntpath.normcase(ntpath.normpath(str(p)))


def _inside(child, parent) -> bool:
    """True when ``child`` equals ``parent`` or lives under it."""
    c = _norm(child)
    p = _norm(parent)
    if p.endswith("\\"):
        return c.startswith(p)
    return c == p or c.startswith(p + "\\")


def _default_read_text(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return None


def _venv_home(cfg_text):
    """The ``home = X`` directory named by a pyvenv.cfg, or None."""
    if not cfg_text:
        return None
    for line in cfg_text.splitlines():
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        if key.strip().lower() == "home":
            value = value.strip()
            if value:
                return value
    return None


def plan(wd, argv, home, timeout_s, ro_binds=(), forbidden=(), which=shutil.which,
         system_root=None, program_files=None, read_text=None,
         local_appdata=None, isfile=None) -> dict:
    """Build the AppContainer plan for one job. Raises ``Refusal`` when unsafe."""
    wd = str(wd)
    home = str(home)
    argv = [str(a) for a in argv]
    if system_root is None:
        system_root = os.environ.get("SystemRoot", "C:\\Windows")
    if program_files is None:
        program_files = os.environ.get("ProgramFiles", "C:\\Program Files")
    if read_text is None:
        read_text = _default_read_text
    if isfile is None:
        isfile = os.path.isfile
    if local_appdata is None:
        local_appdata = os.environ.get("LOCALAPPDATA") or ntpath.join(
            home, "AppData", "Local")

    # Resolve the interpreter.
    if ntpath.isabs(argv[0]):
        exe = argv[0]
    else:
        exe = which(argv[0])
        if not exe:
            raise Refusal(f"interpreter not found on PATH: {argv[0]!r}")
    if _STORE_MARKER in _norm(exe):
        raise Refusal(
            "The Microsoft Store Python cannot run inside an AppContainer. "
            "Install Python from python.org and put python on PATH."
        )
    base = ntpath.basename(exe).lower()
    read_sidecar = read_text  # an injected callable, not Path.read_text
    sidecar = read_sidecar(exe + ".__target__")
    if sidecar is not None:
        target = ""
        for line in sidecar.splitlines():
            line = line.strip()
            if line:
                target = line
                break
        if not ntpath.isabs(target):
            target = ntpath.normpath(ntpath.join(ntpath.dirname(exe), target))
        if (not target or ntpath.basename(target).lower() != "python.exe"
                or not isfile(target)):
            raise Refusal(
                f"The Python launcher at {exe} points to {target or 'nothing'} "
                f"through {exe}.__target__, which is not a usable python.exe. "
                "Reinstall Python from python.org."
            )
        exe = target
    elif base == "py.exe":
        raise Refusal(
            "The py launcher picks its interpreter outside the sandbox. "
            "Use python (not py) in the test command."
        )
    argv[0] = exe

    interp_dir = ntpath.dirname(exe)

    # Candidate grants: the interpreter, its venv (if any), then ro_binds.
    candidates = [interp_dir]
    parent = ntpath.dirname(interp_dir)
    read_cfg = read_text  # an injected callable, not Path.read_text
    venv_home = _venv_home(read_cfg(ntpath.join(parent, "pyvenv.cfg")))
    if venv_home:
        candidates.append(parent)
        candidates.append(venv_home)
    candidates.extend(str(p) for p in ro_binds)

    grants = [{"path": wd, "access": "full"}]
    seen = {_norm(wd)}
    # Attribute-only grants on every ancestor of the workspace inside home.
    # These carry no inheritance and only read attributes, so they are exempt
    # from the safety checks below.
    ancestor = ntpath.dirname(wd)
    while ancestor and ancestor != ntpath.dirname(ancestor):
        if _inside(ancestor, home):
            key = _norm(ancestor)
            if key not in seen:
                seen.add(key)
                grants.append({"path": ancestor, "access": "attrs"})
        ancestor = ntpath.dirname(ancestor)
    for path in candidates:
        if _inside(path, system_root) or _inside(path, program_files):
            continue
        # Every read grant must be safe; attrs grants are exempt.
        drive, tail = ntpath.splitdrive(path)
        if not drive:
            raise Refusal(f"grant path is not absolute: {path!r}")
        if tail in ("\\", "/"):
            raise Refusal(f"grant path is a drive root: {path!r}")
        if _norm(path) == _norm(home):
            raise Refusal(f"grant path is the home directory: {path!r}")
        for f in forbidden:
            if _inside(path, f) or _inside(f, path):
                raise Refusal(f"grant path overlaps a forbidden path: {path!r}")
        key = _norm(path)
        if key in seen:
            continue
        seen.add(key)
        grants.append({"path": path, "access": "read"})

    env = {
        "SystemRoot": system_root,
        "PATH": ";".join([interp_dir, ntpath.join(system_root, "System32"), system_root]),
        "USERPROFILE": ntpath.join(wd, ".home"),
        "HOME": ntpath.join(wd, ".home"),
        "TEMP": ntpath.join(wd, ".tmp"),
        "TMP": ntpath.join(wd, ".tmp"),
        "LOCALAPPDATA": local_appdata,
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUTF8": "1",
        "PYTHONPATH": ntpath.join(wd, ".drone_site"),
        "AEDELGARD_DEVNULL": ntpath.join(wd, ".tmp", "devnull"),
    }
    store = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if store and any(_norm(p) == _norm(store) for p in ro_binds):
        env["PLAYWRIGHT_BROWSERS_PATH"] = store
    limits = {"timeout_s": timeout_s, "max_processes": 64, "max_memory_mb": 2048}

    return {
        "profile": PROFILE_NAME,
        "argv": argv,
        "grants": grants,
        "env": env,
        "limits": limits,
        "capabilities": [],
    }


class GrantLedger:
    """A JSON list of ``{"sid", "path"}`` grants, written before granting."""

    def __init__(self, path):
        self.path = str(path)

    def _load(self) -> list:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return []
        if not isinstance(data, list):
            return []
        out = []
        for entry in data:
            if isinstance(entry, dict) and "sid" in entry and "path" in entry:
                out.append({"sid": entry["sid"], "path": entry["path"],
                            "access": entry.get("access")})
        return out

    def _save(self, entries) -> None:
        directory = os.path.dirname(self.path) or "."
        os.makedirs(directory, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(entries, fh)

    def pending(self) -> list:
        return self._load()

    def record(self, sid, grants) -> None:
        entries = self._load()
        for grant in grants:
            entries.append({"sid": sid, "path": grant["path"],
                            "access": grant.get("access")})
        self._save(entries)

    def sweep(self, revoke) -> int:
        """Revoke every pending grant; keep the ones that failed. Returns count."""
        remaining = []
        revoked = 0
        for entry in self._load():
            try:
                revoke(entry["sid"], entry["path"], entry.get("access"))
            except Exception:
                remaining.append(entry)
            else:
                revoked += 1
        self._save(remaining)
        return revoked


_RUN_LOCK = threading.Lock()


def run(plan, ledger, api):
    """Grant, spawn, and always revoke. Never grants a capability.

    The whole body runs under a process-wide lock: every job shares one profile
    and one ledger, so a second run's sweep must never revoke a first run's live
    grants. Any failure while granting or spawning is a failed run that still
    sweeps everything in ``finally``.
    """
    with _RUN_LOCK:
        if plan.get("capabilities"):
            raise Refusal("the AppContainer sandbox never carries capabilities")
        ledger.sweep(api.revoke)
        sid = api.ensure_profile(plan["profile"])
        grants = plan["grants"]
        ledger.record(sid, grants)
        wd = grants[0]["path"]
        try:
            try:
                for grant in grants:
                    api.grant(sid, grant["path"], grant["access"])
                return api.spawn(plan["argv"], wd, plan["env"], sid, plan["limits"],
                                 plan["capabilities"])
            except Exception as exc:
                return (1, f"sandbox spawn failed: {exc}")
        finally:
            ledger.sweep(api.revoke)


def appcontainer_supported() -> bool:
    """True only on Windows with ``userenv.CreateAppContainerProfile``."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return hasattr(ctypes.windll.userenv, "CreateAppContainerProfile")
    except Exception:
        return False


class Win32Api:
    """The real Win32 backend: AppContainer profile, ACL grants, job-object spawn.

    ``ctypes`` and the DLLs are loaded lazily inside methods, so importing this
    module on Linux is safe. Every Win32 function has argtypes and restype set.
    """

    def __init__(self):
        self._dlls = {}
        self._sids = {}

    # -- lazy DLL loading ---------------------------------------------------

    def _dll(self, name):
        """Load (once) and return a Win32 DLL with ``use_last_error``."""
        dll = self._dlls.get(name)
        if dll is None:
            import ctypes
            dll = ctypes.WinDLL(name, use_last_error=True)
            self._dlls[name] = dll
        return dll

    def _kernel32(self):
        return self._dll("kernel32")

    def _advapi32(self):
        return self._dll("advapi32")

    def _userenv(self):
        return self._dll("userenv")

    # -- helpers ------------------------------------------------------------

    def _sid(self, s):
        """Convert a SID string to a PSID the caller must ``LocalFree``."""
        import ctypes
        import ctypes.wintypes
        advapi32 = self._advapi32()
        advapi32.ConvertStringSidToSidW.argtypes = [ctypes.wintypes.LPCWSTR,
                                                    ctypes.POINTER(ctypes.c_void_p)]
        advapi32.ConvertStringSidToSidW.restype = ctypes.wintypes.BOOL
        psid = ctypes.c_void_p()
        if not advapi32.ConvertStringSidToSidW(s, ctypes.byref(psid)):
            raise OSError(ctypes.get_last_error(), "ConvertStringSidToSidW failed")
        return psid

    def _local_free(self, ptr):
        """Free a pointer returned by the Win32 API."""
        import ctypes
        kernel32 = self._kernel32()
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        if ptr:
            kernel32.LocalFree(ptr)

    # -- profile ------------------------------------------------------------

    def ensure_profile(self, name):
        """Return the AppContainer SID string for ``name``, creating it if needed."""
        import ctypes
        import ctypes.wintypes
        cached = self._sids.get(name)
        if cached is not None:
            return cached
        userenv = self._userenv()
        advapi32 = self._advapi32()
        userenv.CreateAppContainerProfile.argtypes = [
            ctypes.wintypes.LPCWSTR, ctypes.wintypes.LPCWSTR,
            ctypes.wintypes.LPCWSTR, ctypes.c_void_p, ctypes.wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p)]
        userenv.CreateAppContainerProfile.restype = ctypes.c_long
        userenv.DeriveAppContainerSidFromAppContainerName.argtypes = [
            ctypes.wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
        userenv.DeriveAppContainerSidFromAppContainerName.restype = ctypes.c_long
        psid = ctypes.c_void_p()
        hr = userenv.CreateAppContainerProfile(
            name, name, "Aedelgard worker drone sandbox", None, 0,
            ctypes.byref(psid))
        if (hr & 0xFFFFFFFF) == 0x800700B7:
            hr = userenv.DeriveAppContainerSidFromAppContainerName(
                name, ctypes.byref(psid))
        if (hr & 0xFFFFFFFF) != 0:
            raise OSError(hr & 0xFFFFFFFF, "CreateAppContainerProfile failed")
        advapi32.ConvertSidToStringSidW.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        advapi32.ConvertSidToStringSidW.restype = ctypes.wintypes.BOOL
        advapi32.FreeSid.argtypes = [ctypes.c_void_p]
        advapi32.FreeSid.restype = ctypes.wintypes.BOOL
        strptr = ctypes.c_void_p()
        try:
            if not advapi32.ConvertSidToStringSidW(psid, ctypes.byref(strptr)):
                raise OSError(ctypes.get_last_error(),
                              "ConvertSidToStringSidW failed")
            sid = ctypes.wstring_at(strptr)
        finally:
            self._local_free(strptr)
            advapi32.FreeSid(psid)
        self._sids[name] = sid
        return sid

    # -- ACLs ---------------------------------------------------------------

    def _set_ace(self, sid, path, mode, perms, inherit, propagate=True):
        """Apply one explicit ACE for ``sid`` on ``path``."""
        import ctypes
        from ctypes import wintypes
        advapi32 = self._advapi32()

        class TRUSTEE_W(ctypes.Structure):
            _fields_ = [("pMultipleTrustee", ctypes.c_void_p),
                        ("MultipleTrusteeOperation", ctypes.c_int),
                        ("TrusteeForm", ctypes.c_int),
                        ("TrusteeType", ctypes.c_int),
                        ("ptstrName", ctypes.c_void_p)]

        class EXPLICIT_ACCESS_W(ctypes.Structure):
            _fields_ = [("grfAccessPermissions", wintypes.DWORD),
                        ("grfAccessMode", ctypes.c_int),
                        ("grfInheritance", wintypes.DWORD),
                        ("Trustee", TRUSTEE_W)]

        advapi32.GetNamedSecurityInfoW.argtypes = [
            wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p)]
        advapi32.GetNamedSecurityInfoW.restype = ctypes.c_long
        advapi32.SetEntriesInAclW.argtypes = [
            ctypes.wintypes.ULONG, ctypes.POINTER(EXPLICIT_ACCESS_W),
            ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        advapi32.SetEntriesInAclW.restype = ctypes.c_long
        advapi32.SetNamedSecurityInfoW.argtypes = [
            wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        advapi32.SetNamedSecurityInfoW.restype = ctypes.c_long
        advapi32.InitializeSecurityDescriptor.argtypes = [
            ctypes.c_void_p, wintypes.DWORD]
        advapi32.InitializeSecurityDescriptor.restype = wintypes.BOOL
        advapi32.SetSecurityDescriptorDacl.argtypes = [
            ctypes.c_void_p, wintypes.BOOL, ctypes.c_void_p, wintypes.BOOL]
        advapi32.SetSecurityDescriptorDacl.restype = wintypes.BOOL
        advapi32.GetSecurityDescriptorControl.argtypes = [
            ctypes.c_void_p, ctypes.POINTER(wintypes.WORD),
            ctypes.POINTER(wintypes.DWORD)]
        advapi32.GetSecurityDescriptorControl.restype = wintypes.BOOL
        advapi32.SetSecurityDescriptorControl.argtypes = [
            ctypes.c_void_p, wintypes.WORD, wintypes.WORD]
        advapi32.SetSecurityDescriptorControl.restype = wintypes.BOOL
        advapi32.SetFileSecurityW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
        advapi32.SetFileSecurityW.restype = wintypes.BOOL

        psid = self._sid(sid)
        old_dacl = ctypes.c_void_p()
        new_dacl = ctypes.c_void_p()
        psd = ctypes.c_void_p()
        try:
            trustee = TRUSTEE_W(None, 0, 0, 0, psid)
            ea = EXPLICIT_ACCESS_W(perms, mode, inherit, trustee)
            err = advapi32.GetNamedSecurityInfoW(
                path, 1, 4, None, None, ctypes.byref(old_dacl), None,
                ctypes.byref(psd))
            if err:
                raise OSError(err, "GetNamedSecurityInfoW failed")
            err = advapi32.SetEntriesInAclW(
                1, ctypes.byref(ea), old_dacl, ctypes.byref(new_dacl))
            if err:
                raise OSError(err, "SetEntriesInAclW failed")
            if propagate:
                err = advapi32.SetNamedSecurityInfoW(
                    path, 1, 4, None, None, new_dacl, None)
                if err:
                    raise OSError(err, "SetNamedSecurityInfoW failed")
            else:
                buf = ctypes.create_string_buffer(64)
                if not advapi32.InitializeSecurityDescriptor(buf, 1):
                    raise OSError(ctypes.get_last_error() or 0,
                                  "InitializeSecurityDescriptor failed")
                if not advapi32.SetSecurityDescriptorDacl(buf, True, new_dacl, False):
                    raise OSError(ctypes.get_last_error() or 0,
                                  "SetSecurityDescriptorDacl failed")
                ctrl = wintypes.WORD()
                rev = wintypes.DWORD()
                if not advapi32.GetSecurityDescriptorControl(
                        psd, ctypes.byref(ctrl), ctypes.byref(rev)):
                    raise OSError(ctypes.get_last_error() or 0,
                                  "GetSecurityDescriptorControl failed")
                if not advapi32.SetSecurityDescriptorControl(
                        buf, 0x1400, ctrl.value & 0x1400):
                    raise OSError(ctypes.get_last_error() or 0,
                                  "SetSecurityDescriptorControl failed")
                if not advapi32.SetFileSecurityW(path, 4, buf):
                    raise OSError(ctypes.get_last_error() or 0,
                                  "SetFileSecurityW failed")
        finally:
            self._local_free(new_dacl)
            self._local_free(psd)
            self._local_free(psid)

    def grant(self, sid, path, access):
        """Grant ``access`` ('full', 'read' or 'attrs') on ``path`` to the SID."""
        if access == "full":
            perms = 0x001F01FF
            inherit = 3
        elif access == "read":
            perms = 0x001200A9
            inherit = 3
        elif access == "attrs":
            perms = 0x00100080
            inherit = 0
        else:
            raise Refusal(f"unknown access: {access!r}")
        self._set_ace(sid, path, 1, perms, inherit, propagate=(access != "attrs"))

    def revoke(self, sid, path, access=None):
        """Revoke every ACE for the SID on ``path``; a missing path is already clean."""
        import ctypes
        import ctypes.wintypes
        if not os.path.exists(path):
            return
        advapi32 = self._advapi32()
        advapi32.GetNamedSecurityInfoW.argtypes = [
            ctypes.wintypes.LPCWSTR, ctypes.c_int, ctypes.wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p)]
        advapi32.GetNamedSecurityInfoW.restype = ctypes.c_long
        psd = ctypes.c_void_p()
        try:
            err = advapi32.GetNamedSecurityInfoW(
                path, 1, 4, None, None, None, None, ctypes.byref(psd))
            if err in (2, 3):
                return
            if err:
                raise OSError(err, "GetNamedSecurityInfoW failed")
        finally:
            self._local_free(psd)
        self._set_ace(sid, path, 4, 0, 0, propagate=(access != "attrs"))

    def has_grant(self, sid, path):
        """True when an ACCESS_ALLOWED ACE for the SID is present on ``path``."""
        import ctypes
        import ctypes.wintypes
        if not os.path.exists(path):
            return False
        advapi32 = self._advapi32()
        advapi32.GetNamedSecurityInfoW.argtypes = [
            ctypes.wintypes.LPCWSTR, ctypes.c_int, ctypes.wintypes.DWORD,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_void_p)]
        advapi32.GetNamedSecurityInfoW.restype = ctypes.c_long
        advapi32.GetAce.argtypes = [ctypes.c_void_p, ctypes.wintypes.DWORD,
                                    ctypes.POINTER(ctypes.c_void_p)]
        advapi32.GetAce.restype = ctypes.wintypes.BOOL
        advapi32.EqualSid.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        advapi32.EqualSid.restype = ctypes.wintypes.BOOL
        psd = ctypes.c_void_p()
        dacl = ctypes.c_void_p()
        psid = self._sid(sid)
        try:
            err = advapi32.GetNamedSecurityInfoW(
                path, 1, 4, None, None, ctypes.byref(dacl), None,
                ctypes.byref(psd))
            if err:
                return False
            if not dacl:
                return False
            count = ctypes.cast(dacl, ctypes.POINTER(ctypes.c_uint16))[2]
            for i in range(count):
                pace = ctypes.c_void_p()
                if not advapi32.GetAce(dacl, i, ctypes.byref(pace)):
                    continue
                ace_type = ctypes.cast(pace, ctypes.POINTER(ctypes.c_ubyte))[0]
                if ace_type == 0:
                    if advapi32.EqualSid(pace.value + 8, psid):
                        return True
            return False
        finally:
            self._local_free(psd)
            self._local_free(psid)

    # -- spawn --------------------------------------------------------------

    def spawn(self, argv, cwd, env, sid, limits, capabilities):
        """Run ``argv`` in the AppContainer under a job object; return (rc, output)."""
        if capabilities:
            raise Refusal("the AppContainer sandbox never carries capabilities")
        import ctypes
        import subprocess
        from ctypes import wintypes

        for key in ("HOME", "TEMP"):
            if key in env:
                os.makedirs(env[key], exist_ok=True)

        pythonpath = env.get("PYTHONPATH")
        if pythonpath:
            os.makedirs(pythonpath, exist_ok=True)
            with open(os.path.join(pythonpath, "sitecustomize.py"), "w",
                      encoding="utf-8") as fh:
                fh.write(SITECUSTOMIZE)
        devnull = env.get("AEDELGARD_DEVNULL")
        if devnull:
            os.makedirs(os.path.dirname(devnull), exist_ok=True)
            with open(devnull, "w", encoding="utf-8"):
                pass

        class SECURITY_ATTRIBUTES(ctypes.Structure):
            _fields_ = [("nLength", wintypes.DWORD),
                        ("lpSecurityDescriptor", ctypes.c_void_p),
                        ("bInheritHandle", wintypes.BOOL)]

        class SECURITY_CAPABILITIES(ctypes.Structure):
            _fields_ = [("AppContainerSid", ctypes.c_void_p),
                        ("Capabilities", ctypes.c_void_p),
                        ("CapabilityCount", wintypes.DWORD),
                        ("Reserved", wintypes.DWORD)]

        class STARTUPINFOW(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD),
                        ("lpReserved", wintypes.LPWSTR),
                        ("lpDesktop", wintypes.LPWSTR),
                        ("lpTitle", wintypes.LPWSTR),
                        ("dwX", wintypes.DWORD),
                        ("dwY", wintypes.DWORD),
                        ("dwXSize", wintypes.DWORD),
                        ("dwYSize", wintypes.DWORD),
                        ("dwXCountChars", wintypes.DWORD),
                        ("dwYCountChars", wintypes.DWORD),
                        ("dwFillAttribute", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD),
                        ("wShowWindow", wintypes.WORD),
                        ("cbReserved2", wintypes.WORD),
                        ("lpReserved2", ctypes.c_void_p),
                        ("hStdInput", wintypes.HANDLE),
                        ("hStdOutput", wintypes.HANDLE),
                        ("hStdError", wintypes.HANDLE)]

        class STARTUPINFOEXW(ctypes.Structure):
            _fields_ = [("StartupInfo", STARTUPINFOW),
                        ("lpAttributeList", ctypes.c_void_p)]

        class PROCESS_INFORMATION(ctypes.Structure):
            _fields_ = [("hProcess", wintypes.HANDLE),
                        ("hThread", wintypes.HANDLE),
                        ("dwProcessId", wintypes.DWORD),
                        ("dwThreadId", wintypes.DWORD)]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64),
                        ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD),
                        ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t),
                        ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t),
                        ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [("ReadOperationCount", ctypes.c_uint64),
                        ("WriteOperationCount", ctypes.c_uint64),
                        ("OtherOperationCount", ctypes.c_uint64),
                        ("ReadTransferCount", ctypes.c_uint64),
                        ("WriteTransferCount", ctypes.c_uint64),
                        ("OtherTransferCount", ctypes.c_uint64)]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                        ("IoInfo", IO_COUNTERS),
                        ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        kernel32 = self._kernel32()

        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.CreatePipe.argtypes = [
            ctypes.POINTER(wintypes.HANDLE), ctypes.POINTER(wintypes.HANDLE),
            ctypes.POINTER(SECURITY_ATTRIBUTES), wintypes.DWORD]
        kernel32.CreatePipe.restype = wintypes.BOOL
        kernel32.SetHandleInformation.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
        kernel32.SetHandleInformation.restype = wintypes.BOOL
        kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            ctypes.POINTER(SECURITY_ATTRIBUTES), wintypes.DWORD, wintypes.DWORD,
            ctypes.c_void_p]
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.InitializeProcThreadAttributeList.argtypes = [
            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
            ctypes.POINTER(ctypes.c_size_t)]
        kernel32.InitializeProcThreadAttributeList.restype = wintypes.BOOL
        kernel32.UpdateProcThreadAttribute.argtypes = [
            ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p,
            ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
        kernel32.UpdateProcThreadAttribute.restype = wintypes.BOOL
        kernel32.CreateProcessW.argtypes = [
            wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p,
            wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
            ctypes.c_void_p, ctypes.POINTER(PROCESS_INFORMATION)]
        kernel32.CreateProcessW.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE,
                                                      wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
        kernel32.ResumeThread.restype = wintypes.DWORD
        kernel32.ReadFile.argtypes = [
            wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        kernel32.ReadFile.restype = wintypes.BOOL
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE,
                                                ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.TerminateJobObject.restype = wintypes.BOOL
        kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.TerminateProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
        kernel32.DeleteProcThreadAttributeList.restype = None

        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = 0x2000 | 0x8 | 0x200 | 0x400
        info.BasicLimitInformation.ActiveProcessLimit = limits["max_processes"]
        info.JobMemoryLimit = limits["max_memory_mb"] * 1024 * 1024
        if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info),
                                                ctypes.sizeof(info)):
            kernel32.CloseHandle(job)
            raise OSError(ctypes.get_last_error(),
                          "SetInformationJobObject failed")

        sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
        r = wintypes.HANDLE()
        w = wintypes.HANDLE()
        if not kernel32.CreatePipe(ctypes.byref(r), ctypes.byref(w),
                                   ctypes.byref(sa), 0):
            kernel32.CloseHandle(job)
            raise OSError(ctypes.get_last_error(), "CreatePipe failed")
        kernel32.SetHandleInformation(r, 1, 0)
        nul = kernel32.CreateFileW("NUL", 0x80000000, 3, ctypes.byref(sa), 3, 0,
                                   None)
        if nul == wintypes.HANDLE(-1).value:
            kernel32.CloseHandle(r)
            kernel32.CloseHandle(w)
            kernel32.CloseHandle(job)
            raise OSError(ctypes.get_last_error(), "CreateFileW failed")

        buf = None
        attr_ok = False
        pi = PROCESS_INFORMATION()
        psid = None
        try:
            size = ctypes.c_size_t()
            kernel32.InitializeProcThreadAttributeList(None, 2, 0,
                                                       ctypes.byref(size))
            buf = ctypes.create_string_buffer(size.value)
            if not kernel32.InitializeProcThreadAttributeList(
                    buf, 2, 0, ctypes.byref(size)):
                raise OSError(ctypes.get_last_error(),
                              "InitializeProcThreadAttributeList failed")
            attr_ok = True
            psid = self._sid(sid)
            sc = SECURITY_CAPABILITIES(psid, None, 0, 0)
            if not kernel32.UpdateProcThreadAttribute(
                    buf, 0, 0x00020009, ctypes.byref(sc), ctypes.sizeof(sc),
                    None, None):
                raise OSError(ctypes.get_last_error(),
                              "UpdateProcThreadAttribute failed")
            handles = (wintypes.HANDLE * 2)(w, nul)
            if not kernel32.UpdateProcThreadAttribute(
                    buf, 0, 0x00020002, ctypes.byref(handles),
                    ctypes.sizeof(handles), None, None):
                raise OSError(ctypes.get_last_error(),
                              "UpdateProcThreadAttribute failed")

            cmdline = ctypes.create_unicode_buffer(
                subprocess.list2cmdline(argv))
            envtext = "".join(
                f"{k}={v}\0" for k, v in
                sorted(env.items(), key=lambda kv: kv[0].upper())) + "\0"
            envblock = ctypes.create_unicode_buffer(envtext, len(envtext) + 1)

            si = STARTUPINFOEXW()
            si.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
            si.StartupInfo.dwFlags = 0x100
            si.StartupInfo.hStdInput = nul
            si.StartupInfo.hStdOutput = w
            si.StartupInfo.hStdError = w
            si.lpAttributeList = ctypes.cast(buf, ctypes.c_void_p)

            if not kernel32.CreateProcessW(
                    None, cmdline, None, None, True,
                    0x00080000 | 0x4 | 0x400 | 0x08000000, envblock, cwd,
                    ctypes.addressof(si), ctypes.byref(pi)):
                raise OSError(ctypes.get_last_error(), "CreateProcessW failed")

            if not kernel32.AssignProcessToJobObject(job, pi.hProcess):
                kernel32.TerminateProcess(pi.hProcess, 1)
                raise OSError(ctypes.get_last_error(),
                              "AssignProcessToJobObject failed")
            if kernel32.ResumeThread(pi.hThread) == 0xFFFFFFFF:
                raise OSError(ctypes.get_last_error(), "ResumeThread failed")

            kernel32.CloseHandle(w)
            w = None
            kernel32.CloseHandle(nul)
            nul = None

            chunks = []
            total = 0

            def reader():
                nonlocal total
                buffer = ctypes.create_string_buffer(65536)
                n = wintypes.DWORD()
                while True:
                    if not kernel32.ReadFile(r, buffer, 65536,
                                             ctypes.byref(n), None):
                        break
                    if n.value == 0:
                        break
                    if total < 2 * 1024 * 1024:
                        chunks.append(buffer.raw[:n.value])
                        total += n.value

            thread = threading.Thread(target=reader, daemon=True)
            thread.start()

            res = kernel32.WaitForSingleObject(
                pi.hProcess, int(limits["timeout_s"] * 1000))
            if res == 0x102:
                kernel32.TerminateJobObject(job, 124)
                rc = 124
            else:
                code = wintypes.DWORD()
                kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
                rc = code.value
                kernel32.TerminateJobObject(job, rc)
            thread.join(10)
            output = b"".join(chunks).decode("utf-8", errors="replace")
            return rc, output
        finally:
            if attr_ok:
                kernel32.DeleteProcThreadAttributeList(buf)
            if pi.hProcess:
                kernel32.CloseHandle(pi.hProcess)
            if pi.hThread:
                kernel32.CloseHandle(pi.hThread)
            kernel32.CloseHandle(job)
            kernel32.CloseHandle(r)
            if w:
                kernel32.CloseHandle(w)
            if nul:
                kernel32.CloseHandle(nul)
            if psid:
                self._local_free(psid)
            local_appdata = env.get("LOCALAPPDATA")
            if local_appdata:
                d = ntpath.join(local_appdata, "Packages",
                                PROFILE_NAME.lower(), "AC", "Temp")
                try:
                    if os.path.isdir(d):
                        for entry in os.listdir(d):
                            target = os.path.join(d, entry)
                            try:
                                if os.path.isdir(target):
                                    shutil.rmtree(target, ignore_errors=True)
                                else:
                                    os.remove(target)
                            except OSError:
                                pass
                except OSError:
                    pass


def default_api():
    """The real backend on Windows; a refusal everywhere else."""
    if sys.platform != "win32":
        raise Refusal("the AppContainer sandbox is only available on Windows")
    return Win32Api()
