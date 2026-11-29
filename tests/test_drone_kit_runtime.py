"""SPEC_drone_kit.md §3-§4 — the kit installs INTO a freshly staged runtime (planner-written).

Contract for harness/runtime.py:
- ``install(..., with_kit=False)``; with the kit, after the core tools, ONE more offline pip call
  installs the pinned kit wheels for this key (fetched from the mirror, sha-checked, written to
  ``<runtime_root>/.download/kit/``).
- marker gains ``"kit": {name: sha256}`` and ``"kit_unavailable": [names]``.
- ``status()`` gains ``"kit"`` (sorted names), ``"kit_current"`` and ``"kit_unavailable"``;
  ``current`` ignores the kit.
- a current runtime without the kit is rebuilt in a fresh staging dir when the kit is asked for.
"""
import hashlib
import io
import json
import subprocess
import tarfile
from pathlib import Path

import pytest

from harness import runtime as rt

KEY = "linux-x86_64"
VERSION = "3.13.16+20261009"
ROOT = Path(__file__).resolve().parent.parent
BASE = "https://aedelgard-minds.s3.eu-north-1.amazonaws.com/runtimes/"
FILENAME = "cpython-3.13.16+20261009-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"


def _archive():
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in {"python/bin/python3": b"#!/bin/sh\necho 3.13\n", "python/lib/os.py": b"#"}.items():
            info = tarfile.TarInfo(name); info.size = len(data); info.mode = 0o755
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


BLOB = _archive()
TOOLS = {"pytest": b"pytest-wheel-bytes"}
KIT = {"cryptography": b"crypto-wheel-bytes", "playwright": b"playwright-wheel-bytes"}


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _kit_entry(name, data):
    fn = f"{name}-1.0-cp313-cp313-manylinux_2_28_x86_64.whl"
    return {"name": name, "version": "1.0", "filename": fn, "url": f"{BASE}kit/{fn}",
            "sha256": _sha(data), "size": len(data)}


def _pins(kit=True, unavailable=False):
    pins = {"version": VERSION, "platforms": {KEY: {
        "url": BASE + FILENAME.replace("+", "%2B"),
        "sha256": _sha(BLOB), "size": len(BLOB), "exe": "python/bin/python3"}}}
    pins["tools"] = [{"name": n, "filename": f"{n}-1.0-py3-none-any.whl",
                      "url": f"{BASE}tools/{n}-1.0-py3-none-any.whl",
                      "sha256": _sha(b), "size": len(b)} for n, b in TOOLS.items()]
    if kit:
        entries = [_kit_entry(n, b) for n, b in KIT.items()]
        if unavailable:
            entries = [e for e in entries if e["name"] != "cryptography"]
            entries.insert(0, {"name": "cryptography", "version": "1.0",
                               "unavailable": f"no wheel for {KEY} in cryptography==1.0"})
        pins["kit"] = {KEY: entries}
    return pins


def _seed(tmp_path):
    seed = tmp_path / "seed"; seed.mkdir(exist_ok=True)
    (seed / FILENAME).write_bytes(BLOB)
    for n, b in TOOLS.items():
        (seed / f"{n}-1.0-py3-none-any.whl").write_bytes(b)
    return seed


class Runs:
    def __init__(self, pip_rc=None):
        self.calls, self.pip_rc = [], pip_rc or {}

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        if "pip" in argv:
            n = len(self.pip())
            rc = self.pip_rc.get(n, 0)
            return subprocess.CompletedProcess(argv, rc, stdout="", stderr="ERROR: kit boom\n")
        return subprocess.CompletedProcess(argv, 0, stdout="3.13.16 (main)\n", stderr="")

    def pip(self):
        return [c for c in self.calls if "pip" in c]


class Fetch:
    def __init__(self, table):
        self.table, self.urls = table, []

    def __call__(self, url):
        self.urls.append(url)
        if url not in self.table:
            raise AssertionError(f"unexpected fetch: {url}")
        return self.table[url]


def _kit_fetch(tampered=None):
    table = {}
    for n, b in KIT.items():
        e = _kit_entry(n, b)
        table[e["url"]] = b"TAMPERED" if n == tampered else b
    return Fetch(table)


def _no_fetch(url):
    raise AssertionError(f"network touched: {url}")


def _marker(data):
    return json.loads((rt.runtime_root(data) / VERSION / rt.MARKER).read_text())


def _kit_wheel_paths(pip_call):
    return [a for a in pip_call if a.endswith(".whl")]


# ── without the kit ────────────────────────────────────────────────────────

def test_install_without_kit_makes_no_kit_pip_call_and_marks_kit_empty(tmp_path):
    data, runs = tmp_path / "d", Runs()
    st = rt.install(data, fetch=_no_fetch, pins=_pins(), key=KEY, run=runs, seed=_seed(tmp_path))
    assert len(runs.pip()) == 1                       # core tools only
    m = _marker(data)
    assert m["kit"] == {} and m["kit_unavailable"] == []
    assert st["current"] is True and st["kit_current"] is False and st["kit"] == []


def test_with_kit_false_is_the_default(tmp_path):
    data, runs = tmp_path / "d", Runs()
    rt.install(data, fetch=_no_fetch, pins=_pins(), key=KEY, run=runs, seed=_seed(tmp_path))
    assert _marker(data)["kit"] == {}


def test_pins_without_a_kit_for_this_key_are_kit_current(tmp_path):
    data = tmp_path / "d"
    st = rt.install(data, fetch=_no_fetch, pins=_pins(kit=False), key=KEY, run=Runs(),
                    seed=_seed(tmp_path))
    assert st["kit_current"] is True and st["kit_unavailable"] == []


# ── with the kit ───────────────────────────────────────────────────────────

def test_install_with_kit_from_scratch_core_then_kit_offline(tmp_path):
    data, runs, fetch = tmp_path / "d", Runs(), _kit_fetch()
    st = rt.install(data, fetch=fetch, pins=_pins(), key=KEY, run=runs, seed=_seed(tmp_path),
                    with_kit=True)
    pips = runs.pip()
    assert len(pips) == 2
    core, kit = pips
    assert any(a.endswith("pytest-1.0-py3-none-any.whl") for a in core)
    for flag in ("-I", "--no-index", "--no-deps", "--disable-pip-version-check", "--no-input"):
        assert flag in kit
    wheels = _kit_wheel_paths(kit)
    assert sorted(Path(w).name for w in wheels) == sorted(_kit_entry(n, b)["filename"] for n, b in KIT.items())
    assert all(Path(w).parent == rt.runtime_root(data) / ".download" / "kit" for w in wheels)
    assert kit[0] == core[0]                          # the same (staging) interpreter
    assert sorted(fetch.urls) == sorted(_kit_entry(n, b)["url"] for n, b in KIT.items())
    m = _marker(data)
    assert m["kit"] == {n: _sha(b) for n, b in KIT.items()}
    assert st["current"] is True and st["kit_current"] is True
    assert st["kit"] == sorted(KIT)


def test_asking_for_the_kit_on_a_current_runtime_rebuilds_it_in_staging(tmp_path):
    data, seed = tmp_path / "d", _seed(tmp_path)
    rt.install(data, fetch=_no_fetch, pins=_pins(), key=KEY, run=Runs(), seed=seed)
    before = _marker(data)["installed_at"]
    runs, fetch = Runs(), _kit_fetch()
    st = rt.install(data, fetch=fetch, pins=_pins(), key=KEY, run=runs, seed=seed, with_kit=True)
    assert len(runs.pip()) == 2                       # one core + one kit, fresh staging
    assert runs.pip()[0][0].find(".staging-") != -1   # installed into STAGING, never the live tree
    m = _marker(data)
    assert m["kit"] == {n: _sha(b) for n, b in KIT.items()} and m["installed_at"] >= before
    assert st["kit_current"] is True
    assert not list(rt.runtime_root(data).glob(".staging-*"))


def test_a_current_runtime_with_the_kit_is_a_no_op(tmp_path):
    data, seed = tmp_path / "d", _seed(tmp_path)
    rt.install(data, fetch=_kit_fetch(), pins=_pins(), key=KEY, run=Runs(), seed=seed, with_kit=True)
    runs = Runs()
    rt.install(data, fetch=_no_fetch, pins=_pins(), key=KEY, run=runs, seed=seed, with_kit=True)
    rt.install(data, fetch=_no_fetch, pins=_pins(), key=KEY, run=runs, seed=seed)
    assert runs.calls == []


def test_a_kit_checksum_mismatch_refuses_and_keeps_the_previous_runtime(tmp_path):
    data, seed = tmp_path / "d", _seed(tmp_path)
    rt.install(data, fetch=_no_fetch, pins=_pins(), key=KEY, run=Runs(), seed=seed)
    old = _marker(data)
    with pytest.raises(rt.RuntimeRefusal) as exc:
        rt.install(data, fetch=_kit_fetch(tampered="playwright"), pins=_pins(), key=KEY,
                   run=Runs(), seed=seed, with_kit=True)
    want = _sha(KIT["playwright"])[:12]
    assert str(exc.value).startswith("The drone kit package playwright did not match its checksum")
    assert f"expected {want}, got {_sha(b'TAMPERED')[:12]}" in str(exc.value)
    assert _marker(data) == old                       # the old runtime is untouched
    st = rt.status(data, pins=_pins(), key=KEY)
    assert st["installed"] and st["current"] and st["kit_current"] is False
    assert not list(rt.runtime_root(data).glob(".staging-*"))


def test_a_failed_kit_pip_refuses_with_pips_last_line(tmp_path):
    data, seed = tmp_path / "d", _seed(tmp_path)
    rt.install(data, fetch=_no_fetch, pins=_pins(), key=KEY, run=Runs(), seed=seed)
    old = _marker(data)
    with pytest.raises(rt.RuntimeRefusal) as exc:
        rt.install(data, fetch=_kit_fetch(), pins=_pins(), key=KEY,
                   run=Runs(pip_rc={2: 1}), seed=seed, with_kit=True)   # 2nd pip call fails (Runs counts from 1)
    assert "ERROR: kit boom" in str(exc.value) and "drone kit" in str(exc.value).lower()
    assert _marker(data) == old
    assert not list(rt.runtime_root(data).glob(".staging-*"))


def test_an_unavailable_entry_is_skipped_and_named(tmp_path):
    data, runs = tmp_path / "d", Runs()
    fetch = _kit_fetch()
    st = rt.install(data, fetch=fetch, pins=_pins(unavailable=True), key=KEY, run=runs,
                    seed=_seed(tmp_path), with_kit=True)
    kit = runs.pip()[1]
    assert [Path(w).name for w in _kit_wheel_paths(kit)] == [_kit_entry("playwright", KIT["playwright"])["filename"]]
    assert not any("cryptography" in u for u in fetch.urls)
    m = _marker(data)
    assert m["kit"] == {"playwright": _sha(KIT["playwright"])}
    assert m["kit_unavailable"] == ["cryptography"]
    assert st["kit_current"] is True and st["kit_unavailable"] == ["cryptography"]
    assert st["kit"] == ["playwright"]


def test_kit_current_turns_false_when_the_pinned_kit_moves(tmp_path):
    data = tmp_path / "d"
    rt.install(data, fetch=_kit_fetch(), pins=_pins(), key=KEY, run=Runs(), seed=_seed(tmp_path),
               with_kit=True)
    moved = _pins()
    moved["kit"][KEY][1]["sha256"] = "0" * 64
    st = rt.status(data, pins=moved, key=KEY)
    assert st["current"] is True and st["kit_current"] is False


# ── boot never asks for it ─────────────────────────────────────────────────

def test_seed_on_boot_never_requests_the_kit_and_never_fetches(tmp_path):
    data, runs = tmp_path / "d", Runs()
    st = rt.seed_on_boot(data, pins=_pins(), key=KEY, run=runs, seed=_seed(tmp_path))
    assert st["installed"] and len(runs.pip()) == 1
    assert _marker(data)["kit"] == {}
    # a current runtime without the kit does NOT make boot reinstall
    runs2 = Runs()
    assert rt.seed_on_boot(data, pins=_pins(), key=KEY, run=runs2, seed=_seed(tmp_path)) is None
    assert runs2.calls == []


# ── the real pins (mirrored 2026-11-06, read back by sha) ──────────────────

def _lock_versions():
    out = {}
    for line in (ROOT / "requirements.lock").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if "==" in line and not line.startswith(("#", "-")):
            name, ver = line.split("==", 1)
            out[name.strip().lower().replace("_", "-")] = ver.split()[0].rstrip("\\").strip(" ;")
    return out


PLATFORMS = ["linux-x86_64", "linux-aarch64", "darwin-arm64", "darwin-x86_64",
             "windows-x86_64", "windows-arm64"]
KIT_NAMES = {"cryptography", "cffi", "pycparser", "playwright", "greenlet", "pyee",
             "typing-extensions"}


def test_the_shipped_pins_carry_a_full_kit_for_every_platform():
    pins = rt.load_pins()
    lock = _lock_versions()
    assert sorted(pins["kit"]) == sorted(PLATFORMS)
    gaps = set()
    for key in PLATFORMS:
        names = set()
        for e in pins["kit"][key]:
            n = e["name"].lower().replace("_", "-")
            names.add(n)
            assert e["version"] == lock[n], (key, n)
            if "unavailable" in e:
                assert "url" not in e and e["unavailable"]
                gaps.add((key, n))
                continue
            assert e["url"] == BASE + "kit/" + e["filename"].replace("+", "%2B")
            assert len(e["sha256"]) == 64 and e["size"] > 0
        assert names == KIT_NAMES, key
    assert gaps == {("darwin-x86_64", "cryptography"), ("windows-arm64", "cryptography")}


def test_the_shipped_pins_carry_both_chromium_builds_for_every_platform():
    pins = rt.load_pins()
    assert sorted(pins["browsers"]) == sorted(PLATFORMS)
    for key in PLATFORMS:
        entries = pins["browsers"][key]
        assert [e["dir"] for e in entries] == ["chromium-1208", "chromium_headless_shell-1208"], key
        for e in entries:
            assert e["revision"] == "1208"
            assert e["url"] == BASE + "kit/browsers/" + e["filename"]
            assert e["filename"].startswith(key + "-") and e["filename"].endswith(".zip")
            assert len(e["sha256"]) == 64 and e["size"] > 10_000_000
            assert e["source_url"].startswith("https://cdn.playwright.dev/")
