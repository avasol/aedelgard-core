"""SPEC_runtime.md — one checked Python for every body. Planner-written."""
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from harness import runtime as rt

KEY = "linux-x86_64"


def _archive(members=None, exe="python/bin/python3"):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in (members or {exe: b"#!/bin/sh\necho 3.13\n", "python/lib/os.py": b"#"}).items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _pins(blob, version="3.13.16+20261009", key=KEY, exe="python/bin/python3"):
    return {"version": version, "platforms": {key: {
        "url": f"https://aedelgard-minds.s3.eu-north-1.amazonaws.com/runtimes/cpython-{version}-{key}.tar.gz",
        "sha256": hashlib.sha256(blob).hexdigest(), "size": len(blob), "exe": exe}}}


def _ok_run(argv, **kw):
    return subprocess.CompletedProcess(argv, 0, stdout="3.13.16 (main)\n", stderr="")


def _install(data, blob, pins=None, run=_ok_run, fetches=None):
    fetches = fetches if fetches is not None else []
    def fetch(url):
        fetches.append(url); return blob
    return rt.install(data, fetch=fetch, pins=pins or _pins(blob), key=KEY, run=run)


# ── §1 pins ────────────────────────────────────────────────────────────────

def test_shipped_pins_cover_six_platforms_on_our_mirror():
    pins = rt.load_pins()
    assert set(pins["platforms"]) == {"linux-x86_64", "linux-aarch64", "darwin-arm64",
                                      "darwin-x86_64", "windows-x86_64", "windows-arm64"}
    assert pins["version"].startswith("3.13.")
    for key, p in pins["platforms"].items():
        assert p["url"].startswith("https://aedelgard-minds.s3.eu-north-1.amazonaws.com/runtimes/"), key
        assert len(p["sha256"]) == 64 and int(p["sha256"], 16) >= 0
        assert p["size"] > 10_000_000
        assert p["exe"] == ("python/python.exe" if key.startswith("windows") else "python/bin/python3")
        assert "freethreaded" not in p["url"] and "+" not in p["url"]   # S3 reads + as a space


@pytest.mark.parametrize("plat,machine,key", [
    ("linux", "x86_64", "linux-x86_64"), ("linux", "aarch64", "linux-aarch64"),
    ("darwin", "arm64", "darwin-arm64"), ("darwin", "x86_64", "darwin-x86_64"),
    ("win32", "AMD64", "windows-x86_64"), ("win32", "ARM64", "windows-arm64"),
    ("linux", "riscv64", None), ("freebsd13", "amd64", None)])
def test_platform_key(plat, machine, key):
    assert rt.platform_key(plat, machine) == key


# ── §2 install ─────────────────────────────────────────────────────────────

def test_install_verifies_extracts_and_marks(tmp_path):
    blob = _archive()
    st = _install(tmp_path, blob)
    assert st["installed"] and st["current"] and st["version"] == "3.13.16+20261009"
    root = tmp_path / "runtime" / "3.13.16+20261009"
    assert Path(st["exe"]) == root / "python" / "bin" / "python3"
    marker = json.loads((root / "runtime.json").read_text())
    assert marker["sha256"] == hashlib.sha256(blob).hexdigest() and marker["platform"] == KEY
    assert rt.interpreter(tmp_path) == st["exe"]
    assert not any(p.name.startswith(".staging") for p in (tmp_path / "runtime").iterdir())


def test_install_twice_does_not_download_again(tmp_path):
    blob, fetches = _archive(), []
    _install(tmp_path, blob, fetches=fetches)
    _install(tmp_path, blob, fetches=fetches)
    assert len(fetches) == 1


def test_checksum_mismatch_is_refused_and_nothing_is_extracted(tmp_path):
    blob = _archive()
    pins = _pins(b"something else")
    with pytest.raises(rt.RuntimeRefusal) as e:
        _install(tmp_path, blob, pins=pins)
    assert pins["platforms"][KEY]["sha256"][:12] in str(e.value)
    assert rt.interpreter(tmp_path) is None
    assert not (tmp_path / "runtime" / "3.13.16+20261009").exists()
    assert not list((tmp_path / "runtime").rglob("*.part"))


@pytest.mark.parametrize("bad", ["../evil.py", "/etc/evil"])
def test_unsafe_archive_members_are_refused(tmp_path, bad):
    blob = _archive({"python/bin/python3": b"x", bad: b"x"})
    with pytest.raises(rt.RuntimeRefusal):
        _install(tmp_path, blob)
    assert rt.interpreter(tmp_path) is None
    assert not (tmp_path.parent / "evil.py").exists()


def test_failed_sanity_check_leaves_nothing(tmp_path):
    def bad_run(argv, **kw):
        return subprocess.CompletedProcess(argv, 1, stdout="", stderr="ImportError: no ssl\nmore\n")
    with pytest.raises(rt.RuntimeRefusal) as e:
        _install(tmp_path, _archive(), run=bad_run)
    assert "ImportError: no ssl" in str(e.value) and "more" not in str(e.value)
    assert rt.interpreter(tmp_path) is None
    assert not [p for p in (tmp_path / "runtime").iterdir() if not p.name.startswith(".download")]


def test_sanity_check_imports_what_the_drone_needs(tmp_path):
    seen = []
    def run(argv, **kw):
        seen.append(argv); return _ok_run(argv)
    _install(tmp_path, _archive(), run=run)
    cmd = " ".join(seen[0])
    assert "-I" in seen[0]
    for mod in ("ssl", "sqlite3", "venv", "ensurepip"):
        assert mod in cmd


def test_unsupported_platform_is_refused(tmp_path):
    with pytest.raises(rt.RuntimeRefusal):
        rt.install(tmp_path, fetch=lambda u: b"", pins=_pins(b"x"), key="linux-riscv64", run=_ok_run)


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="POSIX permissions")
def test_installed_tree_is_read_only(tmp_path):
    st = _install(tmp_path, _archive())
    exe = Path(st["exe"])
    assert not os.access(exe.parent, os.W_OK)
    with pytest.raises(OSError):
        (exe.parent / "planted").write_text("x")
    rt.remove(tmp_path)
    assert not (tmp_path / "runtime").exists()


def test_upgrade_keeps_exactly_one_previous_version(tmp_path):
    for v in ("3.13.14+1", "3.13.15+2", "3.13.16+3"):
        blob = _archive({"python/bin/python3": v.encode()})
        _install(tmp_path, blob, pins=_pins(blob, version=v))
    names = sorted(p.name for p in (tmp_path / "runtime").iterdir() if not p.name.startswith("."))
    assert names == ["3.13.15+2", "3.13.16+3"]
    assert "3.13.16+3" in rt.interpreter(tmp_path)


def test_status_reports_not_current_after_a_new_pin(tmp_path):
    blob = _archive()
    _install(tmp_path, blob)
    st = rt.status(tmp_path, pins=_pins(blob, version="3.13.99+9"), key=KEY)
    assert st["installed"] is False and st["pinned_version"] == "3.13.99+9"
    assert rt.status(tmp_path, pins=_pins(blob), key=KEY)["current"] is True


# ── §3 venvs ───────────────────────────────────────────────────────────────

def test_venv_dir_is_outside_the_project_and_stable(tmp_path):
    proj = tmp_path / "proj"; proj.mkdir()
    a, b = rt.venv_dir(tmp_path / "data", proj), rt.venv_dir(tmp_path / "data", str(proj) + "/")
    assert a == b and a.parent == tmp_path / "data" / "venvs" and proj not in a.parents


def test_ensure_venv_needs_the_runtime(tmp_path):
    proj = tmp_path / "proj"; proj.mkdir()
    with pytest.raises(rt.RuntimeRefusal):
        rt.ensure_venv(tmp_path / "data", proj)


def _fake_venv_run(calls):
    def run(argv, **kw):
        calls.append(list(argv))
        if "venv" in argv:
            d = Path(argv[-1]); (d / "bin").mkdir(parents=True, exist_ok=True)
            home = str(Path(argv[0]).parent)
            (d / "pyvenv.cfg").write_text(f"home = {home}\n")
            (d / "bin" / "python").write_text("")
        return _ok_run(argv)
    return run


def test_ensure_venv_creates_then_reuses_then_rebuilds_on_a_new_runtime(tmp_path):
    data = tmp_path / "data"; proj = tmp_path / "proj"; proj.mkdir()
    _install(data, _archive())
    calls = []
    v1 = rt.ensure_venv(data, proj, run=_fake_venv_run(calls))
    assert v1["created"] and calls[-1][:3] == [rt.interpreter(data), "-m", "venv"]
    assert json.loads((Path(v1["path"]) / "aedelgard-venv.json").read_text())["project"] == os.path.realpath(proj)
    v2 = rt.ensure_venv(data, proj, run=_fake_venv_run(calls))
    assert v2["created"] is False and len(calls) == 1
    blob = _archive({"python/bin/python3": b"new"})
    _install(data, blob, pins=_pins(blob, version="3.13.17+1"))
    v3 = rt.ensure_venv(data, proj, run=_fake_venv_run(calls))
    assert v3["created"] is True and "3.13.17+1" in calls[-1][0]


def test_requirements_hashed_uses_require_hashes(tmp_path):
    data = tmp_path / "data"; proj = tmp_path / "proj"; proj.mkdir()
    _install(data, _archive())
    calls = []
    rt.ensure_venv(data, proj, run=_fake_venv_run(calls))
    (proj / "requirements.txt").write_text(
        "# deps\nrequests==2.32.3 --hash=sha256:aaaa\nidna==3.7 \\\n    --hash=sha256:bbbb\n")
    r = rt.install_requirements(data, proj, run=_fake_venv_run(calls))
    assert r["installed"] and r["hashed"] is True
    cmd = calls[-1]
    assert "--require-hashes" in cmd and "--no-input" in cmd and "--disable-pip-version-check" in cmd


def test_requirements_unhashed_says_so_and_lock_wins(tmp_path):
    data = tmp_path / "data"; proj = tmp_path / "proj"; proj.mkdir()
    _install(data, _archive())
    calls = []
    rt.ensure_venv(data, proj, run=_fake_venv_run(calls))
    (proj / "requirements.txt").write_text("requests\n")
    r = rt.install_requirements(data, proj, run=_fake_venv_run(calls))
    assert r["hashed"] is False and "--require-hashes" not in calls[-1]
    (proj / "requirements.lock").write_text("requests==2 --hash=sha256:aa\n")
    r = rt.install_requirements(data, proj, run=_fake_venv_run(calls))
    assert r["file"].endswith("requirements.lock") and r["hashed"] is True


def test_no_requirements_file(tmp_path):
    data = tmp_path / "data"; proj = tmp_path / "proj"; proj.mkdir()
    _install(data, _archive())
    rt.ensure_venv(data, proj, run=_fake_venv_run([]))
    assert rt.install_requirements(data, proj, run=_fake_venv_run([]))["installed"] is False


# ── §4 the drone uses it ───────────────────────────────────────────────────

def test_resolve_interpreter_prefers_venv_then_runtime_and_refuses_without(tmp_path, monkeypatch):
    """ONE PYTHON (SPEC_drone_job_env §1): no runtime means a refusal, never the host's Python."""
    data = tmp_path / "data"; proj = tmp_path / "proj"; proj.mkdir(); data.mkdir()
    cmd = ["python", "-m", "pytest"]
    with pytest.raises(rt.RuntimeRefusal):
        rt.resolve_test_cmd(data, proj, cmd)
    _install(data, _archive())
    out, kind, binds = rt.resolve_test_cmd(data, proj, cmd)
    assert out[0] == rt.interpreter(data) and out[1:] == cmd[1:] and kind == "runtime"
    assert binds == [str(Path(rt.interpreter(data)).parents[2])]
    v = rt.ensure_venv(data, proj, run=_fake_venv_run([]))
    out, kind, binds = rt.resolve_test_cmd(data, proj, cmd)
    assert out[0] == v["python"] and kind == "venv"
    assert v["path"] in binds and str(Path(rt.interpreter(data)).parents[2]) in binds


@pytest.mark.parametrize("name", ["python", "python3", "py", "python.exe"])
def test_every_python_spelling_is_resolved(tmp_path, name):
    data = tmp_path / "data"; proj = tmp_path / "proj"; proj.mkdir()
    _install(data, _archive())
    assert rt.resolve_test_cmd(data, proj, [name, "x.py"])[1] == "runtime"


def test_forbidden_for_runner_exempts_runtime_and_venvs(tmp_path):
    data = tmp_path / "data"
    for d in ("runtime", "venvs", "palace", "keys"):
        (data / d).mkdir(parents=True)
    (data / ".env").write_text("K=1")
    forb = {Path(p).name for p in rt.forbidden_for_runner(data)}
    assert forb == {"palace", "keys", ".env"}


# ── review round 1 ────────────────────────────────────────────────────────

def test_newest_install_wins_not_name_order(tmp_path, monkeypatch):
    clock = iter(range(1, 100))
    monkeypatch.setattr(rt.time, "time", lambda: float(next(clock)))
    for v in ("3.13.16+1", "3.13.9+2", "3.13.10+3"):
        blob = _archive({"python/bin/python3": v.encode()})
        _install(tmp_path, blob, pins=_pins(blob, version=v))
    assert "3.13.10+3" in rt.interpreter(tmp_path)
    names = sorted(p.name for p in (tmp_path / "runtime").iterdir() if not p.name.startswith("."))
    assert names == ["3.13.10+3", "3.13.9+2"]          # 3.13.16+1 was the oldest INSTALL


def test_windows_layout_binds_the_version_dir(tmp_path):
    blob = _archive({"python/python.exe": b"x", "python/Lib/os.py": b"#"}, exe="python/python.exe")
    _install(tmp_path, blob, pins=_pins(blob, exe="python/python.exe"))
    proj = tmp_path / "proj"; proj.mkdir()
    out, kind, binds = rt.resolve_test_cmd(tmp_path, proj, ["python", "t.py"])
    assert kind == "runtime" and binds == [str(tmp_path / "runtime" / "3.13.16+20261009")]
    assert rt.version_dir(tmp_path) == tmp_path / "runtime" / "3.13.16+20261009"


def test_32_bit_x86_is_not_supported():
    assert rt.platform_key("linux", "i686") is None and rt.platform_key("win32", "x86") is None


# ── ONE PYTHON: system_python and the system fallback were withdrawn (SPEC_drone_job_env §1,
#    2026-10-15); their two tests went with them. tests/test_one_python.py guards the refusal.
