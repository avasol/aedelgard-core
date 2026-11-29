"""SPEC_runtime_seed.md — the pinned Python and pytest ship inside every installer. Planner-written."""
import hashlib
import io
import json
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from harness import runtime as rt

KEY = "linux-x86_64"
ROOT = Path(__file__).resolve().parent.parent


def _archive():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in {"python/bin/python3": b"#!/bin/sh\necho 3.13\n", "python/lib/os.py": b"#"}.items():
            info = tarfile.TarInfo(name); info.size = len(data); info.mode = 0o755
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


BLOB = _archive()
WHEELS = {"pytest": b"pytest-wheel-bytes", "pluggy": b"pluggy-wheel-bytes"}
BASE = "https://aedelgard-minds.s3.eu-north-1.amazonaws.com/runtimes/"
FILENAME = "cpython-3.13.16+20261009-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _pins(blob=BLOB, tools=True, version="3.13.16+20261009"):
    pins = {"version": version, "platforms": {KEY: {
        "url": BASE + FILENAME.replace("+", "%2B"),
        "sha256": _sha(blob), "size": len(blob), "exe": "python/bin/python3"}}}
    if tools:
        pins["tools"] = [{"name": n, "filename": f"{n}-1.0-py3-none-any.whl",
                          "url": f"{BASE}tools/{n}-1.0-py3-none-any.whl",
                          "sha256": _sha(b), "size": len(b)} for n, b in WHEELS.items()]
    return pins


def _seed(tmp_path, blob=BLOB, wheels=WHEELS):
    seed = tmp_path / "seed"; seed.mkdir(exist_ok=True)
    (seed / FILENAME).write_bytes(blob)            # unquoted filename on disk
    for n, b in wheels.items():
        (seed / f"{n}-1.0-py3-none-any.whl").write_bytes(b)
    return seed


class Runs:
    def __init__(self, pip_rc=0):
        self.calls, self.pip_rc = [], pip_rc

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        if "pip" in argv:
            return subprocess.CompletedProcess(argv, self.pip_rc, stdout="", stderr="ERROR: boom\n")
        return subprocess.CompletedProcess(argv, 0, stdout="3.13.16 (main)\n", stderr="")

    def pip(self):
        return [c for c in self.calls if "pip" in c]


def _no_fetch(url):
    raise AssertionError(f"network touched: {url}")


def _marker(data):
    return json.loads((rt.runtime_root(data) / "3.13.16+20261009" / rt.MARKER).read_text())


# ── §2 seed_dir ────────────────────────────────────────────────────────────

def test_seed_dir_honours_env(monkeypatch, tmp_path):
    monkeypatch.setenv("AEDELGARD_RUNTIME_SEED", str(tmp_path / "nowhere"))
    assert rt.seed_dir() == tmp_path / "nowhere"


def test_seed_dir_frozen_bundle(monkeypatch, tmp_path):
    monkeypatch.delenv("AEDELGARD_RUNTIME_SEED", raising=False)
    (tmp_path / "runtime_seed").mkdir()
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert rt.seed_dir() == tmp_path / "runtime_seed"


def test_seed_dir_none_from_source(monkeypatch):
    monkeypatch.delenv("AEDELGARD_RUNTIME_SEED", raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert rt.seed_dir() is None


# ── §2 install from the seed ───────────────────────────────────────────────

def test_install_from_matching_seed_never_touches_network(tmp_path):
    data = tmp_path / "d"; runs = Runs()
    st = rt.install(data, fetch=_no_fetch, pins=_pins(), key=KEY, run=runs, seed=_seed(tmp_path))
    assert st["installed"] and st["current"]
    assert st["source"] == "seed"
    assert sorted(st["tools"]) == ["pluggy", "pytest"]
    m = _marker(data)
    assert m["source"] == "seed"
    assert m["tools"] == {n: _sha(b) for n, b in WHEELS.items()}


def test_tools_are_installed_into_the_staging_interpreter_offline(tmp_path):
    data = tmp_path / "d"; runs = Runs()
    rt.install(data, fetch=_no_fetch, pins=_pins(), key=KEY, run=runs, seed=_seed(tmp_path))
    pips = runs.pip()
    assert len(pips) == 1
    argv = pips[0]
    assert ".staging-" in argv[0] and argv[0].endswith("python/bin/python3")
    assert argv[1:9] == ["-I", "-m", "pip", "install", "--no-index", "--no-deps",
                         "--disable-pip-version-check", "--no-input"]
    wheels = sorted(Path(a).name for a in argv[9:])
    assert wheels == ["pluggy-1.0-py3-none-any.whl", "pytest-1.0-py3-none-any.whl"]


def test_seed_with_moved_pin_falls_back_to_mirror(tmp_path):
    data = tmp_path / "d"; fetched = []
    new_blob = _archive_variant()
    wheels = dict(WHEELS)

    def fetch(url):
        fetched.append(url)
        if url.endswith(".tar.gz"):
            return new_blob
        return wheels[url.rsplit("/", 1)[-1].split("-")[0]]

    st = rt.install(data, fetch=fetch, pins=_pins(blob=new_blob), key=KEY, run=Runs(),
                    seed=_seed(tmp_path))          # seed holds the OLD archive
    assert st["installed"] and st["source"] == "mirror"
    assert any(u.endswith(".tar.gz") for u in fetched)
    assert not any(u.endswith(".whl") for u in fetched)   # wheels still matched the seed


def _archive_variant():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in {"python/bin/python3": b"#!/bin/sh\necho 3.13.17\n", "python/lib/os.py": b"#"}.items():
            info = tarfile.TarInfo(name); info.size = len(data); info.mode = 0o755
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_no_seed_fetches_everything_from_mirror(tmp_path):
    data = tmp_path / "d"; fetched = []

    def fetch(url):
        fetched.append(url)
        return BLOB if url.endswith(".tar.gz") else WHEELS[url.rsplit("/", 1)[-1].split("-")[0]]

    st = rt.install(data, fetch=fetch, pins=_pins(), key=KEY, run=Runs(), seed=None)
    assert st["source"] == "mirror" and len(fetched) == 3


def test_tampered_tool_from_mirror_is_refused_and_nothing_installed(tmp_path):
    data = tmp_path / "d"

    def fetch(url):
        return BLOB if url.endswith(".tar.gz") else b"evil"

    with pytest.raises(rt.RuntimeRefusal) as exc:
        rt.install(data, fetch=fetch, pins=_pins(), key=KEY, run=Runs(), seed=None)
    assert "drone tool" in str(exc.value) and "checksum" in str(exc.value)
    assert not rt.status(data, pins=_pins(), key=KEY)["installed"]


def test_failed_pip_removes_staging_and_refuses(tmp_path):
    data = tmp_path / "d"
    with pytest.raises(rt.RuntimeRefusal) as exc:
        rt.install(data, fetch=_no_fetch, pins=_pins(), key=KEY, run=Runs(pip_rc=1), seed=_seed(tmp_path))
    assert "Installing the drone tools failed" in str(exc.value) and "boom" in str(exc.value)
    root = rt.runtime_root(data)
    assert not any(p.name.startswith(".staging-") for p in root.iterdir())
    assert not rt.status(data, pins=_pins(), key=KEY)["installed"]


def test_pins_without_tools_make_no_pip_call(tmp_path):
    runs = Runs()
    st = rt.install(tmp_path / "d", fetch=_no_fetch, pins=_pins(tools=False), key=KEY, run=runs,
                    seed=_seed(tmp_path))
    assert st["current"] and runs.pip() == [] and st["tools"] == []


def test_runtime_without_tools_is_not_current_and_reinstalls(tmp_path):
    data = tmp_path / "d"; seed = _seed(tmp_path)
    rt.install(data, fetch=_no_fetch, pins=_pins(tools=False), key=KEY, run=Runs(), seed=seed)
    assert rt.status(data, pins=_pins(), key=KEY)["current"] is False
    runs = Runs()
    st = rt.install(data, fetch=_no_fetch, pins=_pins(), key=KEY, run=runs, seed=seed)
    assert st["current"] and len(runs.pip()) == 1


# ── §2 seed_on_boot ────────────────────────────────────────────────────────

def test_seed_on_boot_installs_offline(tmp_path, monkeypatch):
    monkeypatch.setattr(rt, "_default_fetch", _no_fetch)
    st = rt.seed_on_boot(tmp_path / "d", pins=_pins(), key=KEY, run=Runs(), seed=_seed(tmp_path))
    assert st["installed"] and st["current"] and st["source"] == "seed"


def test_seed_on_boot_does_nothing_without_seed_or_when_current(tmp_path, monkeypatch):
    monkeypatch.setattr(rt, "_default_fetch", _no_fetch)
    data = tmp_path / "d"
    assert rt.seed_on_boot(data, pins=_pins(), key=KEY, run=Runs(), seed=None) is None
    assert rt.seed_on_boot(data, pins=_pins(), key=KEY, run=Runs(), seed=tmp_path / "missing") is None
    seed = _seed(tmp_path)
    rt.seed_on_boot(data, pins=_pins(), key=KEY, run=Runs(), seed=seed)
    runs = Runs()
    assert rt.seed_on_boot(data, pins=_pins(), key=KEY, run=runs, seed=seed) is None
    assert runs.calls == []


def test_seed_on_boot_ignores_a_seed_the_pin_has_moved_past(tmp_path, monkeypatch):
    monkeypatch.setattr(rt, "_default_fetch", _no_fetch)
    assert rt.seed_on_boot(tmp_path / "d", pins=_pins(blob=_archive_variant()), key=KEY,
                           run=Runs(), seed=_seed(tmp_path)) is None


def test_seed_on_boot_missing_wheel_returns_error_never_raises(tmp_path, monkeypatch):
    monkeypatch.setattr(rt, "_default_fetch", _no_fetch)
    seed = _seed(tmp_path, wheels={"pytest": WHEELS["pytest"]})   # pluggy absent
    out = rt.seed_on_boot(tmp_path / "d", pins=_pins(), key=KEY, run=Runs(), seed=seed)
    assert out["installed"] is False and "network" in out["error"].lower()


# ── §3 boot wiring ─────────────────────────────────────────────────────────

def test_tower_seeds_the_runtime_at_boot():
    src = (ROOT / "tower" / "app.py").read_text(encoding="utf-8")
    assert "seed_on_boot(" in src
    assert "Runtime seeded from the package" in src


# ── §4 packaging ───────────────────────────────────────────────────────────

def _load_stager():
    import importlib.util
    spec = importlib.util.spec_from_file_location("runtime_seed", ROOT / "packaging" / "runtime_seed.py")
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod


def test_stage_writes_verified_seed(tmp_path):
    rs = _load_stager(); fetched = []

    def fetch(url):
        fetched.append(url)
        return BLOB if url.endswith(".tar.gz") else WHEELS[url.rsplit("/", 1)[-1].split("-")[0]]

    out = tmp_path / "seed"
    paths = rs.stage(KEY, out, pins=_pins(), fetch=fetch)
    names = sorted(p.name for p in paths)
    assert names == sorted([FILENAME, "pluggy-1.0-py3-none-any.whl", "pytest-1.0-py3-none-any.whl"])
    assert (out / FILENAME).read_bytes() == BLOB
    fetched.clear()
    rs.stage(KEY, out, pins=_pins(), fetch=fetch)
    assert fetched == []                                # already right, never re-fetched


def test_stage_refuses_mismatch_and_unknown_key(tmp_path):
    rs = _load_stager()
    with pytest.raises(SystemExit):
        rs.stage(KEY, tmp_path / "s", pins=_pins(), fetch=lambda u: b"wrong")
    with pytest.raises(SystemExit):
        rs.stage("plan9-mips", tmp_path / "s2", pins=_pins(), fetch=lambda u: BLOB)


def test_shell_spec_carries_the_seed_and_refuses_without_it():
    src = (ROOT / "packaging" / "common" / "aedelgard_body.spec").read_text(encoding="utf-8")
    assert "runtime_seed" in src and "AEDELGARD_REQUIRE_SEED" in src


@pytest.mark.parametrize("driver", ["packaging/windows/build_msix.ps1",
                                    "packaging/linux/build_appimage.sh",
                                    "packaging/mac/build_app.sh"])
def test_every_build_driver_stages_the_seed(driver):
    src = (ROOT / driver).read_text(encoding="utf-8")
    assert "runtime_seed.py" in src and "AEDELGARD_REQUIRE_SEED" in src
