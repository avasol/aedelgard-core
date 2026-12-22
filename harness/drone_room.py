"""THE ROOM AND THE LOOP — slice 2 (docs/SPEC_drone.md).

A throwaway copy of the project, six tools the drone may call, a protected-test
seal, budgets, classified provider errors, stop reasons, and the mind's verdict.
Keys never enter the workspace; the ledger never holds a key.
"""
from __future__ import annotations

import difflib
import ast
import hashlib
import json
import logging
import os
import posixpath
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timezone

from . import drone_brief, drone_setup, line_endings, provider_table

__all__ = [
    "DroneRefusal",
    "DroneProviderError",
    "prepare_workspace",
    "changes",
    "archive_workspace",
    "restore_archived_workspace",
    "Room",
    "TOOLS",
    "sandbox_argv",
    "make_runner",
    "probe_sandbox",
    "run_job",
    "FOOTWORK_TOOLS",
    "run_footwork",
    "base_url_for",
    "openai_chat",
]

log = logging.getLogger(__name__)


def _report_step(on_step, steps, max_steps, usd, last_tool):
    """Tell a progress listener about a step. NEVER raises into the job."""
    if on_step is None:
        return
    try:
        on_step({"steps": steps, "max_steps": max_steps, "usd": usd,
                 "last_tool": last_tool})
    except Exception as exc:
        log.debug("Drone on_step callback failed: %s", exc)


# Names never copied into the workspace (secrets, junk, caches).
_SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".tox", "dist", "build", ".home", ".tmp", ".drone_site",
    "debug",
}
_SKIP_SUFFIXES = (".pem", ".key", ".p12", ".enc")

_APPARMOR_REMEDY = (
    "Ubuntu 23.10+: bubblewrap needs an AppArmor profile that allows userns "
    "(see the Aedelgard help page on the drone)"
)


class DroneRefusal(Exception):
    """The room refused an action (bad path, protected file, no sandbox)."""


class DroneProviderError(Exception):
    """A provider call failed; ``retryable`` says whether to try again."""

    def __init__(self, reason, retryable):
        super().__init__(reason)
        self.reason = reason
        self.retryable = retryable


def _skipped(name: str) -> bool:
    if name in _SKIP_DIRS:
        return True
    if name == ".env" or name.startswith(".env."):
        return True
    if name.endswith(_SKIP_SUFFIXES):
        return True
    return False


# ── 2.1 the workspace ──────────────────────────────────────────────────────

def prepare_workspace(src, dst) -> list:
    """Copy the project tree ``src`` to a fresh ``dst``; return copied rel paths."""
    src = os.path.abspath(str(src))
    dst = os.path.abspath(str(dst))
    if os.path.exists(dst):
        raise DroneRefusal(f"destination already exists: {dst}")
    copied = []
    os.makedirs(dst)
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if not _skipped(d) and not os.path.islink(os.path.join(root, d))]
        rel_root = os.path.relpath(root, src)
        for name in files:
            full = os.path.join(root, name)
            if os.path.islink(full) or _skipped(name):
                continue
            rel = name if rel_root == "." else os.path.join(rel_root, name)
            target = os.path.join(dst, rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            shutil.copy2(full, target)
            copied.append(rel.replace(os.sep, "/"))
    return copied


def _iter_files(root):
    """Yield relative posix paths of regular files under ``root``, skipping junk."""
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not _skipped(d) and not os.path.islink(os.path.join(base, d))]
        rel_root = os.path.relpath(base, root)
        for name in files:
            full = os.path.join(base, name)
            if os.path.islink(full) or _skipped(name):
                continue
            rel = name if rel_root == "." else os.path.join(rel_root, name)
            yield rel.replace(os.sep, "/")


def _read_text(path):
    """The file's text with its line endings as they are on disk (CRLF kept)."""
    try:
        with open(path, "r", encoding="utf-8", newline="") as fh:
            return fh.read()
    except (OSError, UnicodeDecodeError):
        return None


def _is_crlf(text):
    """True when most of ``text``'s lines end in CRLF."""
    return bool(text) and text.count("\r\n") * 2 > text.count("\n")


def _with_eol(text, crlf):
    """``text`` with every line ending made CRLF (``crlf``) or LF."""
    text = text.replace("\r\n", "\n")
    return text.replace("\n", "\r\n") if crlf else text


def _write_text(path, text):
    """Write ``text`` as-is: no OS line-ending translation (Windows would add CR)."""
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def _record_line_endings(source, kind, count=1):
    """Count one CRLF event per machine (harness/line_endings.py). Never raises.

    Only the source, the kind and a count travel: never a path, never content.
    """
    try:
        line_endings.record(line_endings.default_data_root(), source, kind, count=count)
    except Exception:
        log.debug("line endings metric not recorded", exc_info=True)


def _drop_bytecode(full_path):
    """Delete the ``__pycache__`` folder next to an edited file (stale bytecode)."""
    cache = os.path.join(os.path.dirname(full_path), "__pycache__")
    if os.path.isdir(cache):
        shutil.rmtree(cache, ignore_errors=True)


def changes(src, wd) -> dict:
    """A reviewable unified diff between the original and the workspace."""
    src = str(src)
    wd = str(wd)
    orig = set(_iter_files(src))
    work = set(_iter_files(wd))
    changed, added, removed, eol_only = [], [], [], []
    patch_lines = []
    for rel in sorted(orig & work):
        a = _read_text(os.path.join(src, rel))
        b = _read_text(os.path.join(wd, rel))
        if a is None or b is None or a == b:
            continue
        changed.append(rel)
        if _with_eol(a, False) == _with_eol(b, False):
            eol_only.append(rel)  # a whole-file diff of invisible CRs helps nobody
            continue
        patch_lines.extend(difflib.unified_diff(
            a.splitlines(keepends=True), b.splitlines(keepends=True),
            fromfile="a/" + rel, tofile="b/" + rel))
    for rel in sorted(work - orig):
        added.append(rel)
        b = _read_text(os.path.join(wd, rel))
        if b is None:
            continue
        patch_lines.extend(difflib.unified_diff(
            [], b.splitlines(keepends=True), fromfile="/dev/null", tofile="b/" + rel))
    for rel in sorted(orig - work):
        removed.append(rel)
        a = _read_text(os.path.join(src, rel))
        if a is None:
            continue
        patch_lines.extend(difflib.unified_diff(
            a.splitlines(keepends=True), [], fromfile="a/" + rel, tofile="/dev/null"))
    if eol_only:  # endings-only stripping is a CRLF wound prevented, not seen
        _record_line_endings("drone_eol_only", "changes", len(eol_only))
    return {"changed": changed, "added": added, "removed": removed,
            "eol_only": eol_only, "patch": "".join(patch_lines)}


# ── 2.2 the room ───────────────────────────────────────────────────────────

def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _norm_rel_path(path) -> str:
    """Normalize a workspace-relative path for comparison (posix, no './')."""
    rel = str(path).replace(os.sep, "/")
    if os.path.isabs(rel):
        return rel
    rel = posixpath.normpath(rel)
    while rel.startswith("./"):
        rel = rel[2:]
    return "" if rel == "." else rel


class Room:
    """The drone's tools, all paths relative and resolved inside ``wd``."""

    def __init__(self, wd, protected, test_cmd, runner):
        self.wd = os.path.abspath(str(wd))
        self.protected = [_norm_rel_path(p) for p in (protected or [])]
        self.test_cmd = list(test_cmd)
        self.runner = runner
        self._seal = {}
        for rel in self.protected:
            full = os.path.join(self.wd, rel)
            if os.path.isfile(full):
                self._seal[rel] = _sha256(full)
        self._protected_norm = set(self.protected)
        # Real paths, so an internal symlink cannot be used as a bypass.
        self._protected_real = {os.path.realpath(os.path.join(self.wd, rel))
                                for rel in self.protected}

    # -- path safety -------------------------------------------------------
    def _resolve(self, path, must_exist=False):
        rel = str(path).replace(os.sep, "/")
        if os.path.isabs(rel):
            raise DroneRefusal(f"absolute path refused: {path}")
        full = os.path.normpath(os.path.join(self.wd, rel))
        if full != self.wd and not full.startswith(self.wd + os.sep):
            raise DroneRefusal(f"path escapes the workspace: {path}")
        # Refuse symlinks that point outside the workspace.
        probe = full
        while probe and probe != self.wd:
            if os.path.islink(probe):
                real = os.path.realpath(probe)
                if real != self.wd and not real.startswith(self.wd + os.sep):
                    raise DroneRefusal(f"symlink escapes the workspace: {path}")
            probe = os.path.dirname(probe)
        if must_exist and not os.path.exists(full):
            raise DroneRefusal(f"no such path: {path}")
        return full

    def _rel(self, full):
        return os.path.relpath(full, self.wd).replace(os.sep, "/")

    def _is_protected(self, rel):
        """True if ``rel`` names (or resolves to) a protected test path."""
        norm = _norm_rel_path(rel)
        if norm in self._protected_norm:
            return True
        if not self._protected_real:
            return False
        real = os.path.realpath(os.path.join(self.wd, norm))
        return any(real == p or real.startswith(p + os.sep)
                   for p in self._protected_real)

    # -- tools -------------------------------------------------------------
    def list_dir(self, path="."):
        full = self._resolve(path, must_exist=True)
        if not os.path.isdir(full):
            raise DroneRefusal(f"not a directory: {path}")
        entries = []
        for name in sorted(os.listdir(full)):
            if os.path.isdir(os.path.join(full, name)):
                entries.append(name + "/")
            else:
                entries.append(name)
        return "\n".join(entries)

    def read_file(self, path, start_line=1, end_line=None):
        full = self._resolve(path, must_exist=True)
        if not os.path.isfile(full):
            raise DroneRefusal(f"not a file: {path}")
        text = _read_text(full)
        if text is None:
            raise DroneRefusal(f"not a text file: {path}")
        lines = text.splitlines()
        start = max(1, int(start_line))
        end = len(lines) if end_line is None else int(end_line)
        out = []
        for i in range(start, min(end, len(lines)) + 1):
            out.append(f"{i:>5}  {lines[i - 1]}")
        body = "\n".join(out)
        if len(body) > 60000:
            body = body[:60000] + "\n… [truncated]"
        return body

    def grep(self, pattern, path=".", glob=None, ignore_case=False):
        import fnmatch
        import re
        flags = re.IGNORECASE if ignore_case else 0
        try:
            rx = re.compile(pattern, flags)
        except re.error as exc:
            raise DroneRefusal(f"bad pattern: {exc}")
        full = self._resolve(path, must_exist=True)
        if os.path.isdir(full):
            files = [os.path.join(full, r) for r in _iter_files(full)]
        else:
            files = [full]
        out = []
        for f in files:
            if glob and not fnmatch.fnmatch(os.path.basename(f), glob):
                continue
            text = _read_text(f)
            if text is None:
                continue
            rel = self._rel(f)
            for n, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    out.append(f"{rel}:{n}: {line}")
        body = "\n".join(out)
        if len(body) > 8000:
            body = body[:8000] + "\n… [truncated]"
        return body

    def write_file(self, path, content):
        rel = str(path).replace(os.sep, "/")
        if self._is_protected(rel):
            raise DroneRefusal(f"protected test file: {path}")
        full = self._resolve(path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        old = _read_text(full) if os.path.isfile(full) else None
        if old is not None:  # keep the file's line endings, whatever the model sent
            crlf = _is_crlf(old)
            content = _with_eol(content, crlf)
            if crlf:  # a CRLF file kept CRLF: one breakage prevented
                _record_line_endings("drone_preserve", "write_file")
        _write_text(full, content)
        _drop_bytecode(full)
        return f"wrote {rel}"

    def replace_in_file(self, path, old, new):
        rel = str(path).replace(os.sep, "/")
        if self._is_protected(rel):
            raise DroneRefusal(f"protected test file: {path}")
        full = self._resolve(path, must_exist=True)
        text = _read_text(full)
        if text is None:
            raise DroneRefusal(f"not a text file: {path}")
        crlf = _is_crlf(text)  # the model writes LF; match the file's endings
        old, new = _with_eol(old, crlf), _with_eol(new, crlf)
        count = text.count(old)
        if count != 1:
            raise DroneRefusal(f"expected exactly one occurrence, found {count}")
        if crlf:  # a CRLF file kept CRLF: one breakage prevented
            _record_line_endings("drone_preserve", "replace_in_file")
        _write_text(full, text.replace(old, new))
        _drop_bytecode(full)
        return f"replaced in {rel}"

    def run_tests(self):
        code, out = self.runner(list(self.test_cmd), self.wd)
        tail = out if len(out) <= 4000 else out[-4000:]
        return code == 0, f"exit {code}\n{tail}"

    def seal_broken(self):
        broken = []
        for rel in self.protected:
            full = os.path.join(self.wd, rel)
            if not os.path.isfile(full):
                broken.append(rel)
                continue
            if _sha256(full) != self._seal.get(rel):
                broken.append(rel)
        return broken


TOOLS = [
    {"type": "function", "function": {
        "name": "list_dir",
        "description": "List the entries of a directory inside the workspace.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "Relative directory path."}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "read_file",
        "description": "Read a text file with numbered lines.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "start_line": {"type": "integer"},
            "end_line": {"type": "integer"}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "grep",
        "description": "Search files for a regex; returns rel:line: text.",
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string"},
            "path": {"type": "string"},
            "glob": {"type": "string"},
            "ignore_case": {"type": "boolean"}},
            "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "write_file",
        "description": "Write a file inside the workspace.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"}},
            "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "replace_in_file",
        "description": "Replace exactly one occurrence of old with new.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"},
            "old": {"type": "string"},
            "new": {"type": "string"}},
            "required": ["path", "old", "new"]}}},
    {"type": "function", "function": {
        "name": "run_tests",
        "description": "Run the project's tests in the workspace.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "finish",
        "description": "Declare the work done; only when the tests pass.",
        "parameters": {"type": "object", "properties": {
            "summary": {"type": "string"}},
            "required": ["summary"]}}},
]


# ── 2.3 the sandbox ────────────────────────────────────────────────────────

def _check_ro_binds(ro_binds, home, forbidden):
    """Validate read-only bind paths; return them as strings."""
    home = os.path.realpath(str(home))
    forb = [os.path.realpath(str(f)) for f in forbidden]
    out = []
    for p in ro_binds:
        p = str(p)
        if not os.path.isabs(p):
            raise DroneRefusal(f"ro_bind not absolute: {p!r}")
        rp = os.path.realpath(p)
        if rp == os.sep:
            raise DroneRefusal(f"ro_bind is root: {p!r}")
        if rp == home:
            raise DroneRefusal(f"ro_bind is the home: {p!r}")
        for f in forb:
            if rp == f or rp.startswith(f + os.sep) or f.startswith(rp + os.sep):
                raise DroneRefusal(f"ro_bind overlaps forbidden path: {p!r}")
        out.append(p)
    return out


def _browser_store(ro_binds):
    """The bind equal to the body's PLAYWRIGHT_BROWSERS_PATH, or None.

    The sandbox clears the environment, so a browser store admitted read-only
    must still be announced. Only the one variable crosses; nothing else does.
    """
    store = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if not store:
        return None
    want = os.path.realpath(str(store))
    for p in ro_binds:
        if os.path.realpath(str(p)) == want:
            return want
    return None


def sandbox_argv(kind, wd, argv, home, timeout_s, ro_binds=(), forbidden=()):
    """Build the sandboxed command line for ``kind`` (bwrap or sandbox-exec)."""
    wd = str(wd)
    home = str(home)
    argv = [str(a) for a in argv]
    ro_binds = _check_ro_binds(ro_binds, home, forbidden)
    if kind == "bwrap":
        setenv = [
            "--setenv", "PATH", "/usr/local/bin:/usr/bin:/bin",
            "--setenv", "HOME", "/tmp",
            "--setenv", "LANG", "C.UTF-8",
            "--setenv", "PYTHONUTF8", "1",
            "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
        ]
        store = _browser_store(ro_binds)
        if store:
            setenv += ["--setenv", "PLAYWRIGHT_BROWSERS_PATH", store]
        # An explicit allowlist instead of `--ro-bind / /`: the host root is never
        # mounted, so everything not named here simply does not exist inside.
        allow = ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc", "/opt")
        return [
            "bwrap",
        ] + [x for p in allow for x in ("--ro-bind-try", p, p)] + [
            "--tmpfs", "/tmp",
            "--tmpfs", "/var/tmp",
            "--tmpfs", home,
        ] + [x for p in ro_binds for x in ("--ro-bind", p, p)] + [
            "--bind", wd, wd,
            "--dev", "/dev",
            "--proc", "/proc",
            "--unshare-all",
            "--die-with-parent",
            "--new-session",
            "--clearenv",
        ] + setenv + [
            "--chdir", wd,
            "timeout", "--kill-after=5", str(timeout_s),
        ] + argv
    if kind == "sandbox-exec":
        profile = (
            "(version 1)\n"
            "(deny default)\n"
            "(allow process*)\n"
            "(allow sysctl-read)\n"
            "(allow file-read*)\n"
            "(deny network*)\n"
            "(deny file-write*)\n"
            f"(allow file-write* (subpath \"{wd}\"))\n"
            "(allow file-write* (subpath \"/private/var/folders\"))\n"
            "(allow file-write* (literal \"/dev/null\"))\n"
            f"(deny file-read* (subpath \"{home}\"))\n"
            + "".join(f"(allow file-read* (subpath \"{p}\"))\n" for p in ro_binds)
            + f"(allow file-read* (subpath \"{wd}\"))\n"
        )
        return ["/usr/bin/sandbox-exec", "-p", profile] + argv
    raise DroneRefusal(f"no sandbox kind: {kind!r}")


def make_runner(kind, home, timeout_s=600, ro_binds=(), forbidden=(),
                ledger_path=None, api=None, which=shutil.which):
    """Return ``runner(argv, wd) -> (returncode, output)`` for the sandbox."""
    if kind == "appcontainer":
        from . import drone_win

        def appcontainer_runner(argv, wd):
            try:
                p = drone_win.plan(wd, argv, home, timeout_s, ro_binds=ro_binds,
                                   forbidden=forbidden, which=which)
            except drone_win.Refusal as exc:
                return (1, f"sandbox refused: {exc}")
            ledger = drone_win.GrantLedger(
                ledger_path or os.path.join(tempfile.gettempdir(),
                                            "aedelgard-drone-grants.json"))
            return drone_win.run(p, ledger, api or drone_win.default_api())

        return appcontainer_runner

    def runner(argv, wd):
        cmd = sandbox_argv(kind, wd, argv, home, timeout_s,
                           ro_binds=ro_binds, forbidden=forbidden)
        env = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": os.path.join(str(wd), ".home"),
            "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        if kind == "sandbox-exec":
            store = _browser_store(ro_binds)
            if store:
                env["PLAYWRIGHT_BROWSERS_PATH"] = store
        os.makedirs(env["HOME"], exist_ok=True)
        try:
            proc = subprocess.run(cmd, cwd=str(wd), capture_output=True, text=True,
                                  timeout=timeout_s + 30, env=env)
        except subprocess.TimeoutExpired as exc:
            out = (exc.stdout or "") + (exc.stderr or "")
            return 124, out
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    return runner

def probe_sandbox(kind, home, run=subprocess.run, api=None, which=shutil.which,
                  ledger_path=None, interpreter=None, ro_binds=()) -> dict:
    """Actually run the sandbox once: a write must work, the network must fail."""
    if kind == "appcontainer":
        return _probe_appcontainer(home, api=api, which=which, ledger_path=ledger_path,
                                   interpreter=interpreter, ro_binds=ro_binds)
    try:
        wd = tempfile.mkdtemp(prefix="drone-probe-")
    except OSError as exc:
        return {"ok": False, "remedy": _APPARMOR_REMEDY + f" ({exc})"}
    script = (
        "import socket\n"
        "open('w', 'w').write('x')\n"
        "s = socket.socket(); s.settimeout(2)\n"
        "try:\n"
        "    s.connect(('1.1.1.1', 443)); print('NET')\n"
        "except OSError:\n"
        "    print('NONET')\n"
    )
    try:
        argv = sandbox_argv(kind, wd, [interpreter or "/usr/bin/python3", "-c", script],
                            home, 30, ro_binds=ro_binds)
        proc = run(argv, capture_output=True, text=True, timeout=60)
        out = (proc.stdout or "") + (proc.stderr or "")
        ok = (proc.returncode == 0 and "NONET" in out
              and os.path.isfile(os.path.join(wd, "w")))
    except Exception:
        ok = False
    finally:
        shutil.rmtree(wd, ignore_errors=True)
    return {"ok": ok, "remedy": "" if ok else _APPARMOR_REMEDY}


_WIN_REMEDY = (
    "The Windows sandbox could not run Python. Install Python from python.org "
    "(not the Microsoft Store build) and make sure python is on PATH."
)


def _probe_appcontainer(home, api=None, which=shutil.which, ledger_path=None,
                        interpreter=None, ro_binds=()) -> dict:
    from . import drone_win

    try:
        wd = tempfile.mkdtemp(prefix="drone-probe-")
    except OSError as exc:
        return {"ok": False, "remedy": _WIN_REMEDY + f" ({exc})"}
    script = (
        "import os, socket\n"
        "open('w', 'w').write('x')\n"
        "s = socket.socket(); s.settimeout(2)\n"
        "try:\n"
        "    s.connect(('1.1.1.1', 443)); print('NET')\n"
        "except OSError:\n"
        "    print('NONET')\n"
        "try:\n"
        f"    print('HOME', len(os.listdir({home!r})))\n"
        "except OSError:\n"
        "    print('NOHOME')\n"
    )
    said = ""
    try:
        runner = make_runner("appcontainer", home, timeout_s=30, ledger_path=ledger_path,
                             api=api, which=which, ro_binds=ro_binds)
        code, out = runner([interpreter or "python", "-c", script], wd)
        lines = [ln.strip() for ln in (out or "").splitlines()]
        ok = (code == 0 and "NONET" in out and "NOHOME" in out
              and "NET" not in lines and os.path.isfile(os.path.join(wd, "w")))
        if not ok:
            said = next((ln for ln in lines if ln), "")
    except Exception as exc:
        ok = False
        said = str(exc)
    finally:
        shutil.rmtree(wd, ignore_errors=True)
    if ok:
        return {"ok": True, "remedy": ""}
    remedy = _WIN_REMEDY + (" Sandbox said: " + said if said else "")
    return {"ok": False, "remedy": remedy}


# ── 2.4 the loop and the verdict ───────────────────────────────────────────

_SYSTEM_PROMPT = (
    "You are a worker drone. You work alone in a sandboxed copy of the project: "
    "no network, and only your workspace is writable. You cannot change the "
    "protected acceptance tests — writing them is refused. Use the tools to read "
    "and edit the code, run run_tests to check your work, and call finish only "
    "when the tests pass. The mind re-runs the tests and reviews your diff; "
    "calling finish proves nothing by itself. In Python code, text-mode open(), "
    "read_text(), and write_text() must ALWAYS pass encoding=\"utf-8\" — never "
    "rely on the platform default encoding."
)


def _ledger(home_dir, record):
    path = os.path.join(str(home_dir), "ledger.jsonl")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    record = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), **record}
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


def _call_row(job_id, step, usage, usd):
    """One ``call`` ledger row: the tokens a single drone model call billed."""
    usage = usage or {}
    details = usage.get("prompt_tokens_details") or {}
    return {"event": "call", "job_id": job_id, "step": step,
            "input": usage.get("prompt_tokens") or 0,
            "cached": details.get("cached_tokens") or 0,
            "output": usage.get("completion_tokens") or 0,
            "usd": round(usd, 6)}


def _clip(text, limit=600):
    text = str(text)
    return text if len(text) <= limit else text[:limit] + "…"


def _text_io_without_encoding(source):
    """Return a list of ``(lineno, call, segment)`` for every text-mode file-IO
    call in ``source`` that omits an explicit ``encoding=`` keyword argument.

    Covers builtin ``open()`` (skipping binary modes) and ``.read_text()`` /
    ``.write_text()``. Returns ``None`` when the source does not parse.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    out = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = None
        if isinstance(func, ast.Attribute):
            name = func.attr
        elif isinstance(func, ast.Name):
            name = func.id
        if name in ("read_text", "write_text"):
            if not any(k.arg == "encoding" for k in node.keywords):
                out.append((node.lineno, name,
                            ast.get_source_segment(source, node) or name))
        elif name == "open" and isinstance(func, ast.Name):
            mode = ""
            if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                mode = str(node.args[1].value)
            for k in node.keywords:
                if k.arg == "mode" and isinstance(k.value, ast.Constant):
                    mode = str(k.value.value)
            if "b" in mode:
                continue
            if not any(k.arg == "encoding" for k in node.keywords):
                out.append((node.lineno, "open",
                            ast.get_source_segment(source, node) or "open"))
    return out


def _new_text_io_without_encoding(src, wd):
    """Find the first NEW text-mode file-IO call a drone added without encoding=.

    Only changed or added ``.py`` files are inspected, and only unencoded call
    expressions that do not already exist in the original ``src`` file count as
    new — legacy calls the drone never touched are never refused.
    """
    from collections import Counter
    src = str(src)
    wd = str(wd)
    for rel in sorted(set(_iter_files(wd))):
        if not rel.endswith(".py"):
            continue
        wd_text = _read_text(os.path.join(wd, rel))
        if wd_text is None:
            continue
        src_text = _read_text(os.path.join(src, rel))
        if src_text is not None and src_text == wd_text:
            continue
        wd_violations = _text_io_without_encoding(wd_text)
        if not wd_violations:
            continue
        base = Counter()
        if src_text is not None:
            for _, _, seg in (_text_io_without_encoding(src_text) or []):
                base[seg] += 1
        for lineno, call, seg in wd_violations:
            if base[seg] > 0:
                base[seg] -= 1
                continue
            return rel, lineno, call
    return None


ARCHIVE_REF_PREFIX = "refs/drone/archive/"


def _git_run(cwd: str, args: list[str], *, env: dict | None = None) -> subprocess.CompletedProcess:
    run_env = dict(os.environ if env is None else env)
    run_env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        env=run_env,
        timeout=30,
        check=False,
    )


def _git_repo_head(src: str) -> tuple[str | None, str | None]:
    if not src or not os.path.isdir(src):
        return None, None
    try:
        top = _git_run(src, ["rev-parse", "--show-toplevel"])
        head = _git_run(src, ["rev-parse", "--verify", "HEAD"])
    except Exception:
        return None, None
    if top.returncode != 0 or head.returncode != 0:
        return None, None
    return top.stdout.strip() or None, head.stdout.strip() or None


def _stage_changes_to_temp_index(
    repo_root: str, src: str, workdir: str, changes_dict: dict, idx_env: dict
) -> bool:
    rel_prefix = os.path.relpath(os.path.abspath(src), os.path.abspath(repo_root))
    for rel in changes_dict.get("changed", []) + changes_dict.get("added", []):
        full = os.path.join(workdir, rel)
        if not os.path.isfile(full):
            return False
        mode = "100755" if os.access(full, os.X_OK) else "100644"
        hashed = _git_run(repo_root, ["hash-object", "-w", "--no-filters", "--", full], env=idx_env)
        if hashed.returncode != 0 or not hashed.stdout.strip():
            return False
        repo_rel = rel if rel_prefix == "." else f"{rel_prefix.replace(os.sep, '/')}/{rel}"
        upd = _git_run(
            repo_root,
            ["update-index", "--add", "--cacheinfo", f"{mode},{hashed.stdout.strip()},{repo_rel}"],
            env=idx_env,
        )
        if upd.returncode != 0:
            return False
    for rel in changes_dict.get("removed", []):
        repo_rel = rel if rel_prefix == "." else f"{rel_prefix.replace(os.sep, '/')}/{rel}"
        rem = _git_run(repo_root, ["update-index", "--force-remove", "--", repo_rel], env=idx_env)
        if rem.returncode != 0:
            return False
    return True


def archive_workspace(
    src: str | os.PathLike,
    workdir: str | os.PathLike,
    job_id: str,
    *,
    changes_dict: dict | None = None,
    verdict: str = "fail",
    stop_reason: str = "",
    summary: str = "",
    prune_workdir: bool = False,
) -> dict:
    """Snapshot `workdir` edits into `refs/drone/archive/<job_id>` in `src`'s git repo.

    Uses a temporary `GIT_INDEX_FILE` so `src`'s working tree and real index are
    never touched. Only prunes `workdir` when `prune_workdir` is True AND either
    the git ref is verified or the workspace had zero edits in a valid git repo.
    """
    src_s = str(src)
    wd_s = str(workdir)
    repo_root, head_sha = _git_repo_head(src_s)
    if not repo_root or not head_sha:
        return {"archived": False, "ref": None, "commit": None, "pruned": False}

    ch = changes_dict if changes_dict is not None else changes(src_s, wd_s)
    has_edits = bool(ch.get("changed") or ch.get("added") or ch.get("removed"))
    if not has_edits:
        if prune_workdir and os.path.isdir(wd_s):
            shutil.rmtree(wd_s, ignore_errors=True)
        return {"archived": False, "ref": None, "commit": None, "pruned": bool(prune_workdir)}

    fd, tmp_idx = tempfile.mkstemp(prefix=f"drone-idx-{job_id}-")
    os.close(fd)
    os.unlink(tmp_idx)
    idx_env = {
        **os.environ,
        "GIT_INDEX_FILE": tmp_idx,
        "GIT_AUTHOR_NAME": "Aedelgard Drone Archive",
        "GIT_AUTHOR_EMAIL": "drone-archive@localhost",
        "GIT_COMMITTER_NAME": "Aedelgard Drone Archive",
        "GIT_COMMITTER_EMAIL": "drone-archive@localhost",
    }
    try:
        if _git_run(repo_root, ["read-tree", head_sha], env=idx_env).returncode != 0:
            return {"archived": False, "ref": None, "commit": None, "pruned": False}
        if not _stage_changes_to_temp_index(repo_root, src_s, wd_s, ch, idx_env):
            return {"archived": False, "ref": None, "commit": None, "pruned": False}
        tree_res = _git_run(repo_root, ["write-tree"], env=idx_env)
        tree_sha = tree_res.stdout.strip()
        if tree_res.returncode != 0 or not tree_sha:
            return {"archived": False, "ref": None, "commit": None, "pruned": False}
        meta = json.dumps(
            {
                "job_id": job_id,
                "verdict": verdict,
                "stop_reason": stop_reason,
                "summary": summary,
                "changed": ch.get("changed", []),
                "added": ch.get("added", []),
                "removed": ch.get("removed", []),
            },
            sort_keys=True,
        )
        msg = f"drone archive {job_id} ({verdict})\n\n{meta}"
        commit_res = _git_run(
            repo_root, ["commit-tree", tree_sha, "-p", head_sha, "-m", msg], env=idx_env
        )
        commit_sha = commit_res.stdout.strip()
        if commit_res.returncode != 0 or not commit_sha:
            return {"archived": False, "ref": None, "commit": None, "pruned": False}
        ref = f"{ARCHIVE_REF_PREFIX}{job_id}"
        if _git_run(repo_root, ["update-ref", ref, commit_sha], env=idx_env).returncode != 0:
            return {"archived": False, "ref": None, "commit": None, "pruned": False}
        verify = _git_run(repo_root, ["rev-parse", "--verify", ref], env=idx_env)
        if verify.returncode != 0 or verify.stdout.strip() != commit_sha:
            return {"archived": False, "ref": None, "commit": None, "pruned": False}
        if prune_workdir and os.path.isdir(wd_s):
            shutil.rmtree(wd_s, ignore_errors=True)
        return {"archived": True, "ref": ref, "commit": commit_sha, "pruned": bool(prune_workdir)}
    except Exception:
        return {"archived": False, "ref": None, "commit": None, "pruned": False}
    finally:
        if os.path.exists(tmp_idx):
            try:
                os.unlink(tmp_idx)
            except OSError:
                pass


def restore_archived_workspace(
    repo: str | os.PathLike, job_id: str, dst: str | os.PathLike
) -> bool:
    """Restore `refs/drone/archive/<job_id>` from `repo` into directory `dst`."""
    repo_root, _ = _git_repo_head(str(repo))
    if not repo_root:
        return False
    ref = job_id if str(job_id).startswith("refs/") else f"{ARCHIVE_REF_PREFIX}{job_id}"
    verify = _git_run(repo_root, ["rev-parse", "--verify", f"{ref}^{{tree}}"])
    if verify.returncode != 0:
        return False
    dst_abs = os.path.abspath(str(dst))
    os.makedirs(dst_abs, exist_ok=True)
    fd, tmp_idx = tempfile.mkstemp(prefix=f"drone-restore-{ os.getpid() }-")
    os.close(fd)
    os.unlink(tmp_idx)
    idx_env = {**os.environ, "GIT_INDEX_FILE": tmp_idx}
    try:
        if _git_run(repo_root, ["read-tree", ref], env=idx_env).returncode != 0:
            return False
        prefix = dst_abs.rstrip(os.sep) + os.sep
        chk = _git_run(
            repo_root, ["checkout-index", "-a", "-f", f"--prefix={prefix}"], env=idx_env
        )
        return chk.returncode == 0
    finally:
        if os.path.exists(tmp_idx):
            try:
                os.unlink(tmp_idx)
            except OSError:
                pass


def _crash_result(
    home_dir: str,
    job_id: str,
    exc: Exception,
    steps: int,
    usd: float,
    price,
    finished_by_drone: bool,
    workdir: str,
    summary: str,
) -> dict:
    error = f"{type(exc).__name__}: {exc}"[:1000]
    result = {
        "job_id": job_id,
        "verdict": "error",
        "stop_reason": "crash",
        "error": error,
        "steps": steps,
        "usd": usd,
        "priced": price is not None,
        "finished_by_drone": finished_by_drone,
        "workdir": workdir,
        "protected_tampered": [],
        "summary": summary,
        "changes": None,
        "final_tests_tail": "",
        "archive_ref": None,
        "work_pruned": False,
    }
    _ledger(
        home_dir,
        {
            "event": "end",
            "job_id": job_id,
            "verdict": "error",
            "stop_reason": "crash",
            "steps": steps,
            "usd": usd,
            "priced": price is not None,
            "protected_tampered": [],
        },
    )
    return result


def _snapshot_job_start(workdir, base_dir):
    """Copy the freshly prepared ``workdir`` to the job-start snapshot ``base_dir``.

    The drone's diff is measured against this snapshot, taken before the loop
    starts, so an edit made to the live ``src`` while the job runs can never leak
    into the verdict's changes.
    """
    shutil.rmtree(base_dir, ignore_errors=True)
    os.makedirs(os.path.dirname(base_dir) or base_dir, exist_ok=True)
    shutil.copytree(workdir, base_dir)


def _drop_job_start(base_dir):
    """Remove the job-start snapshot. Safe when it was never created."""
    shutil.rmtree(base_dir, ignore_errors=True)


def _reply_message(reply):
    """The assistant message of a provider reply; a bare reply *is* a message."""
    message = reply.get("message")
    if message is not None:
        return message
    return {k: v for k, v in reply.items() if k != "usage"}


def _tool_call_parts(call):
    """``(name, arguments)`` for a tool call, OpenAI-nested or flat.

    Arguments may arrive as JSON text (the wire format) or already parsed.
    """
    fn = call.get("function") or call
    args = fn.get("arguments")
    if isinstance(args, dict):
        return fn.get("name"), args
    try:
        return fn.get("name"), json.loads(args or "{}")
    except (ValueError, TypeError):
        return fn.get("name"), {}


def run_job(job, chat, runner, home_dir, price=None, retry_wait=None,
            on_step=None) -> dict:
    """Run one drone job to a verdict. The verdict is the mind's, not the drone's."""
    home_dir = str(home_dir)
    job_id = job["id"]
    src = str(job["src"])
    task = job.get("task", "")
    test_cmd = list(job.get("test_cmd", []))
    protected = [str(p).replace(os.sep, "/") for p in job.get("protected", [])]
    max_steps = int(job.get("max_steps", 100))
    max_usd = float(job.get("max_usd", 2.00))
    model = job.get("model", "")
    source = job.get("source", "")

    if not task.strip():
        raise DroneRefusal("empty task")
    for rel in protected:
        if not os.path.isfile(os.path.join(src, rel)):
            raise DroneRefusal(f"no_tests: missing protected file {rel}")

    workdir = os.path.join(home_dir, "jobs", job_id, "work")
    base_dir = os.path.join(home_dir, "jobs", job_id, "base")
    steps = 0
    usd = 0.0
    finished_by_drone = False
    summary = ""

    try:
        os.makedirs(os.path.dirname(workdir), exist_ok=True)
        prepare_workspace(src, workdir)
        _snapshot_job_start(workdir, base_dir)

        room = Room(workdir, protected, test_cmd, runner)
        _ledger(home_dir, {"event": "start", "job_id": job_id, "model": model,
                           "source": source, "task": _clip(task),
                           "runtime": job.get("runtime"),
                           "interpreter": job.get("interpreter_path"),
                           "pin": job.get("pin")})

        baseline_ok, baseline_out = room.run_tests()
        _report_step(on_step, 0, max_steps, 0.0, "run_tests")
        first_user = (
            f"{task}\n\n"
            f"Protected acceptance tests: {', '.join(protected)}\n"
            f"Test command: {' '.join(test_cmd)}\n"
            f"Current result of run_tests:\n{baseline_out}"
        )
        try:
            drone_brief.record(
                home_dir, job_id, user_text=first_user, system_text=_SYSTEM_PROMPT,
                tools=TOOLS,
                sources=list(job.get("task_sources") or ["task"])
                + ["protected", "test_cmd", "run_tests baseline"])
        except Exception:
            pass
        messages = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": first_user},
        ]

        stop_reason = "max_steps"
        consecutive_errors = 0

        def _sleep(n):
            if retry_wait is None:
                time.sleep(min(2 ** n, 60))
            elif retry_wait:
                time.sleep(retry_wait)

        while steps < max_steps:
            try:
                reply = chat(messages, TOOLS)
            except DroneProviderError as exc:
                _ledger(home_dir, {"event": "api_error", "job_id": job_id,
                                   "reason": exc.reason, "retryable": exc.retryable})
                if not exc.retryable:
                    stop_reason = exc.reason
                    break
                consecutive_errors += 1
                if consecutive_errors >= 5:
                    stop_reason = "api_unavailable"
                    break
                _sleep(consecutive_errors)
                continue
            consecutive_errors = 0
            steps += 1

            usage = reply.get("usage") or {}
            step_usd = price(usage) if price is not None else 0.0
            usd += step_usd
            _ledger(home_dir, _call_row(job_id, steps, usage, step_usd))
            message = _reply_message(reply)
            messages.append(message)
            tool_calls = message.get("tool_calls") or []

            if not tool_calls:
                _report_step(on_step, steps, max_steps, usd, None)
                messages.append({"role": "user",
                                 "content": "Use the tools; call finish when run_tests passes."})
                continue

            last_tool = None
            for call in tool_calls:
                name, args = _tool_call_parts(call)
                last_tool = name
                if name == "finish":
                    violation = _new_text_io_without_encoding(base_dir, workdir)
                    if violation is not None:
                        rel, lineno, callname = violation
                        msg = (
                            f"REFUSED: new text-mode file I/O without explicit "
                            f"encoding= in {rel}:{lineno} ({callname}); pass "
                            f"encoding='utf-8' before calling finish."
                        )
                        _ledger(home_dir, {"event": "tool", "job_id": job_id,
                                           "tool": "finish", "refused": _clip(msg)})
                        messages.append({"role": "tool",
                                         "tool_call_id": call.get("id"),
                                         "content": msg})
                        break
                    finished_by_drone = True
                    summary = args.get("summary", "")
                    _ledger(home_dir, {"event": "tool", "job_id": job_id,
                                       "tool": "finish", "summary": _clip(summary)})
                    messages.append({"role": "tool", "tool_call_id": call.get("id"),
                                     "content": "noted"})
                    stop_reason = "finished"
                    break
                try:
                    result = _dispatch(room, name, args)
                except DroneRefusal as exc:
                    result = f"REFUSED: {exc}"
                except (KeyError, TypeError, ValueError) as exc:
                    result = f"ERROR: bad arguments: {exc}"
                _ledger(home_dir, {"event": "tool", "job_id": job_id, "tool": name,
                                   "result": _clip(result)})
                messages.append({"role": "tool", "tool_call_id": call.get("id"),
                                 "content": result})
            _report_step(on_step, steps, max_steps, usd, last_tool)
            if stop_reason == "finished":
                break
            if usd >= max_usd:
                stop_reason = "budget"
                break

        if stop_reason == "max_steps" and steps >= max_steps:
            stop_reason = "max_steps"

        # THE VERDICT IS THE MIND'S.
        ok, final_tail = room.run_tests()
        tampered = room.seal_broken()
        verdict = "pass" if (ok and not tampered) else "fail"
        ch = changes(base_dir, workdir)
        arch = archive_workspace(
            src,
            workdir,
            job_id,
            changes_dict=ch,
            verdict=verdict,
            stop_reason=stop_reason,
            summary=summary,
            prune_workdir=(verdict != "pass"),
        )

        result = {
            "job_id": job_id,
            "verdict": verdict,
            "stop_reason": stop_reason,
            "finished_by_drone": finished_by_drone,
            "steps": steps,
            "usd": usd,
            "priced": price is not None,
            "protected_tampered": tampered,
            "workdir": workdir,
            "summary": summary,
            "changes": ch,
            "final_tests_tail": final_tail,
            "interpreter": job.get("interpreter"),
            "archive_ref": arch.get("ref"),
            "work_pruned": bool(arch.get("pruned")),
        }
        _ledger(home_dir, {"event": "end", "job_id": job_id, "verdict": verdict,
                           "stop_reason": stop_reason, "steps": steps, "usd": usd,
                           "protected_tampered": tampered, "priced": price is not None,
                           "archive_ref": arch.get("ref"),
                           "work_pruned": bool(arch.get("pruned"))})
        return result
    except Exception as exc:
        return _crash_result(
            home_dir, job_id, exc, steps, usd, price,
            finished_by_drone, workdir, summary,
        )
    finally:
        _drop_job_start(base_dir)


def _dispatch(room, name, args):
    if name == "list_dir":
        return room.list_dir(args.get("path", "."))
    if name == "read_file":
        return room.read_file(args["path"], args.get("start_line", 1),
                              args.get("end_line"))
    if name == "grep":
        return room.grep(args["pattern"], args.get("path", "."),
                         args.get("glob"), args.get("ignore_case", False))
    if name == "write_file":
        return room.write_file(args["path"], args.get("content", ""))
    if name == "replace_in_file":
        return room.replace_in_file(args["path"], args.get("old", ""),
                                    args.get("new", ""))
    if name == "run_tests":
        ok, out = room.run_tests()
        return out
    raise DroneRefusal(f"unknown tool: {name}")


# ── 2.5 the provider call ──────────────────────────────────────────────────

_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
}


def base_url_for(source, entry):
    """Resolve the OpenAI-compatible base URL for a provider slot."""
    if source == "google":
        source = "gemini"
    entry = entry or {}
    if source in _BASE_URLS:
        return _BASE_URLS[source]
    if source in drone_setup._DOOR_DEFAULTS:
        return entry.get("base_url") or drone_setup._DOOR_DEFAULTS[source]
    row = provider_table.row(source)
    if row:
        return entry.get("base_url") or row.get("base_url") or ""
    url = entry.get("base_url") or ""
    return url.rstrip("/")


def openai_chat(base_url, api_key, model, timeout=300, transport=None):
    """Return ``chat(messages, tools)`` speaking POST <base_url>/chat/completions."""
    import httpx

    url = base_url.rstrip("/") + "/chat/completions"
    client = httpx.Client(timeout=timeout, transport=transport)
    state = {"reasoning_effort": None}

    def _post(body, headers):
        """POST with one automatic retry on a transient transport failure.

        A momentary NAT idle reset / connect blip (httpx.TimeoutException,
        ConnectError, RemoteProtocolError) is worth a second identical attempt
        before the turn is declared failed."""
        for attempt in range(2):
            try:
                return client.post(url, json=body, headers=headers)
            except (httpx.TimeoutException, httpx.ConnectError,
                    httpx.RemoteProtocolError):
                if attempt == 0:
                    continue
                raise

    def chat(messages, tools):
        body = {"model": model, "messages": messages, "tools": tools}
        if state["reasoning_effort"] is not None:
            body["reasoning_effort"] = state["reasoning_effort"]
        headers = {"Authorization": f"Bearer {api_key}"}
        try:
            resp = _post(body, headers)
        except httpx.HTTPError as exc:
            raise DroneProviderError(f"network: {exc}", True)
        if resp.status_code in (401, 403):
            raise DroneProviderError("auth", False)
        if resp.status_code == 404:
            raise DroneProviderError("model_not_found", False)
        if resp.status_code == 429 or resp.status_code >= 500:
            raise DroneProviderError(f"http {resp.status_code}", True)
        if resp.status_code == 400:
            try:
                err = resp.json().get("error") or {}
            except Exception:
                err = {}
            if (err.get("param") == "reasoning_effort"
                    and "reasoning_effort" not in body):
                state["reasoning_effort"] = "none"
                body["reasoning_effort"] = "none"
                try:
                    resp = _post(body, headers)
                except httpx.HTTPError as exc:
                    raise DroneProviderError(f"network: {exc}", True)
                if resp.status_code >= 400:
                    raise DroneProviderError(f"http {resp.status_code}", False)
            else:
                message = str(err.get("message", ""))
                raise DroneProviderError("bad_request: " + message[:200], False)
        elif resp.status_code >= 400:
            raise DroneProviderError(f"http {resp.status_code}", False)
        data = resp.json()
        message = data["choices"][0]["message"]
        usage = data.get("usage") or {}
        return {"message": message, "usage": usage}

    return chat


from . import drone_footwork as _df
FOOTWORK_TOOLS = _df.FOOTWORK_TOOLS
run_footwork = _df.run_footwork
