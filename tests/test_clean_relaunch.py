"""THE CLEAN RELAUNCH (2026-09-30): restart, update and first-run setup.

Field report (macOS + Windows 11): Restart did nothing,
Check-for-update never restarted or reloaded, and first-run setup with an
Aedelgard key hung on "Ready - refresh to enter chat" in a native window that
cannot refresh. Root cause: every relaunch path re-exec'd the body WITHOUT
retiring the native window child (only Quit did), so the fresh body found the
orphaned window alive and merely brought the stale page to front.
"""
import hashlib
import importlib.util
import io
import json
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SRC = (REPO / "packaging" / "common" / "body_launch.py").read_text(encoding="utf-8")


def _load():
    spec = importlib.util.spec_from_file_location(
        "body_launch_relaunch", REPO / "packaging" / "common" / "body_launch.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Exit(Exception):
    def __init__(self, code):
        self.code = code


@pytest.fixture()
def bl(monkeypatch):
    mod = _load()
    calls = []
    monkeypatch.setattr(mod, "_kill_window_child", lambda: calls.append("kill_window"))
    monkeypatch.setattr(mod, "_kill_tray_child", lambda: calls.append("kill_tray"))
    monkeypatch.setattr(mod.os, "_exit", lambda code: (_ for _ in ()).throw(_Exit(code)))
    mod._calls = calls
    return mod


def _fake_popen(calls, fail=False):
    class P:
        def __init__(self, argv, **kw):
            if fail:
                raise OSError("spawn denied")
            calls.append(("spawn", list(argv)))
    return P


# ── the relaunch itself ─────────────────────────────────────────────────────
def test_relaunch_retires_window_and_tray_before_spawning(bl, monkeypatch):
    import subprocess
    monkeypatch.setattr(subprocess, "Popen", _fake_popen(bl._calls))
    monkeypatch.setattr(bl.sys, "argv", ["body", "--logon", "--port", "8080"])
    with pytest.raises(_Exit) as e:
        bl.relaunch()
    assert e.value.code == 0
    assert bl._calls[:2] == ["kill_window", "kill_tray"]
    kind, argv = bl._calls[2]
    assert kind == "spawn"
    assert "--logon" not in argv            # a requested restart comes back WITH a window
    assert argv[-2:] == ["--port", "8080"]


def test_spawn_failure_exits_nonzero(bl, monkeypatch):
    import subprocess
    monkeypatch.setattr(subprocess, "Popen", _fake_popen(bl._calls, fail=True))
    with pytest.raises(_Exit) as e:
        bl._relaunch_body("test")
    assert e.value.code == 3


def test_kill_tray_child_terminates_and_forgets():
    mod = _load()

    class Child:
        terminated = False
        def poll(self): return None
        def terminate(self): Child.terminated = True

    mod._TRAY_CHILD = Child()
    mod._kill_tray_child()
    assert Child.terminated and mod._TRAY_CHILD is None
    mod._kill_tray_child()                   # idempotent with nothing to kill


def test_every_restart_path_goes_through_the_clean_relaunch():
    assert "Popen(_self_executable_argv()" not in SRC
    for anchor in ("def relaunch()", "    def _restart_body()"):
        body = SRC.split(anchor)[1].split("\ndef ")[0].split("\n    def ")[0]
        assert "_relaunch_body(" in body, anchor
    win_tray = SRC.split("def run_tray(")[1].split("\ndef ")[0]
    restart = win_tray.split("    def _restart(icon, item):")[1].split("\n    def ")[0]
    assert "_relaunch_body(" in restart
    relaunch_core = SRC.split("def _relaunch_body(")[1].split("\ndef ")[0]
    assert relaunch_core.index("_kill_window_child()") < relaunch_core.index("Popen(")


# ── check for update always answers ─────────────────────────────────────────
class _Resp(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): return False


def _mind_zip():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("harness/agent.py", "# new mind\n")
    return buf.getvalue()


@pytest.fixture()
def upd(tmp_path, monkeypatch):
    mod = _load()
    monkeypatch.setattr(mod, "user_data_dir", lambda: tmp_path)
    mind = tmp_path / "mind"
    mind.mkdir()
    (mind / ".version").write_text("1.0.0", encoding="utf-8")
    (mind / "old.py").write_text("# old mind\n", encoding="utf-8")
    return mod, tmp_path


def _serve(monkeypatch, mod, manifest, payload=b""):
    import urllib.request
    def fake(url, timeout=None):
        return _Resp(json.dumps(manifest).encode() if url.endswith("manifest.json") else payload)
    monkeypatch.setattr(urllib.request, "urlopen", fake)


def test_already_latest_says_so(upd, monkeypatch):
    mod, _ = upd
    _serve(monkeypatch, mod, {"version": "1.0.0"})
    staged, note = mod._perform_mind_update()
    assert staged is None and "Already on the latest Mind (1.0.0)" in note


def test_update_stages_and_leaves_the_live_mind_alone(upd, monkeypatch):
    """2026-10-23: the live mind is never renamed while the body runs — a
    Windows dir with open handles cannot be renamed (WinError 32). The verified
    new mind is STAGED to mind.next and applied at the next boot. See
    tests/test_staged_mind_update.py for the full staged contract."""
    mod, root = upd
    z = _mind_zip()
    _serve(monkeypatch, mod, {"version": "2.0.0", "url": "https://x/mind.zip",
                              "sha256": hashlib.sha256(z).hexdigest()}, z)
    staged, note = mod._perform_mind_update()
    assert staged == "2.0.0" and "restart" in note.lower()
    assert (root / "mind" / ".version").read_text(encoding="utf-8") == "1.0.0"  # untouched
    assert (root / "mind" / "old.py").exists()
    assert (root / "mind.next" / ".version").read_text(encoding="utf-8") == "2.0.0"


def test_bad_checksum_is_refused_and_named(upd, monkeypatch):
    mod, root = upd
    _serve(monkeypatch, mod, {"version": "2.0.0", "url": "https://x/m.zip", "sha256": "0" * 64}, _mind_zip())
    staged, note = mod._perform_mind_update()
    assert staged is None and "integrity" in note
    assert (root / "mind" / "old.py").exists()
    assert not (root / "mind.next").exists()


# ── the pages stop asking for an impossible refresh ─────────────────────────
def test_setup_and_keys_pages_never_ask_for_a_refresh():
    setup = (REPO / "tower" / "templates" / "setup.html").read_text(encoding="utf-8")
    keys = (REPO / "tower" / "templates" / "keys.html").read_text(encoding="utf-8")
    assert "refresh to enter chat" not in setup
    assert "reload this page" not in keys
    assert "tries>180" in setup and "tries > 180" in keys
