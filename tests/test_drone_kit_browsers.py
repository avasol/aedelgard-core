"""SPEC_drone_kit.md §5-§6 — the consent card's words and the browser layer (planner-written).

Contract for the NEW module harness/drone_kit.py:
- constants WHAT, WHY, WHERE, LINUX_LINE, CRYPTO_LINE, DENIED (the exact sentences of §5);
- ``payload_bytes(pins, key) -> int``: sum of ``size`` of every available kit wheel + browser zip;
- ``card(pins, key) -> {"title", "body", "size_bytes", "command"}``;
- ``browsers_current(pins, key, browsers_dir) -> bool``;
- ``install_browsers(pins, key, browsers_dir, fetch=None) -> list[str]`` (dirs installed);
- ``launch_probe(exe, browsers_dir, run=subprocess.run) -> str``.
"""
import hashlib
import io
import math
import os
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from harness import drone_kit as dk
from harness import runtime as rt

BASE = "https://aedelgard-minds.s3.eu-north-1.amazonaws.com/runtimes/kit/"
MB = 1_000_000


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _zip(members):
    """members: {arcname: (bytes, unix_mode)}"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, (data, mode) in members.items():
            zi = zipfile.ZipInfo(name)
            zi.external_attr = (stat.S_IFREG | mode) << 16
            zf.writestr(zi, data)
    return buf.getvalue()


SCRIPT = b"#!/bin/sh\necho kit-alive\n"
CHROME = _zip({"chrome-linux/chrome": (SCRIPT, 0o755), "chrome-linux/README": (b"r", 0o644)})
SHELL = _zip({"chrome-linux/headless_shell": (SCRIPT, 0o755)})


def _pins(key="linux-x86_64", crypto=True, chrome=CHROME, shell=SHELL):
    kit = [{"name": "playwright", "version": "1.58.0", "filename": "pw.whl", "url": BASE + "pw.whl",
            "sha256": "a" * 64, "size": 40 * MB}]
    if crypto:
        kit.append({"name": "cryptography", "version": "50.0.2", "filename": "c.whl",
                    "url": BASE + "c.whl", "sha256": "b" * 64, "size": 4 * MB + 1})
    else:
        kit.append({"name": "cryptography", "version": "50.0.2", "unavailable": "no wheel"})
    browsers = []
    for name, d, blob in (("chromium", "chromium-1208", chrome),
                          ("chromium-headless-shell", "chromium_headless_shell-1208", shell)):
        fn = f"{key}-{name}.zip"
        browsers.append({"name": name, "revision": "1208", "dir": d, "filename": fn,
                         "url": BASE + "browsers/" + fn, "sha256": _sha(blob), "size": len(blob),
                         "source_url": "https://cdn.playwright.dev/x/" + fn})
    return {"kit": {key: kit}, "browsers": {key: browsers}}


class Fetch:
    def __init__(self, pins, key, override=None):
        self.table = {e["url"]: b for e, b in zip(pins["browsers"][key], (CHROME, SHELL))}
        self.table.update(override or {})
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        return self.table[url]


# ── the card ───────────────────────────────────────────────────────────────

def test_the_card_sentences_are_the_owners_words():
    assert dk.WHAT == ("Aedelgard will download Playwright and its Chromium browser, plus cryptography, "
                       "from Aedelgard's own servers ({mb} MB). Each file is checked against a pinned "
                       "fingerprint before it is installed.")
    assert dk.WHY == ("Without Playwright the drone cannot see. It can write and test code, but it "
                      "cannot open a web page, take a screenshot, or check in a real browser that what "
                      "it built looks and works right.")
    assert dk.WHERE == ("It installs once into this body's own Python and browser store, and every drone "
                        "job uses it. Nothing is installed system-wide.")
    assert dk.LINUX_LINE == ("Chromium may also need system libraries that Aedelgard cannot install; "
                             "if so, setup will name them.")
    assert dk.CRYPTO_LINE == "cryptography is not available for this platform and will be skipped."
    assert dk.DENIED == ("The drone kit was not installed: the drone cannot see web pages until you "
                         "run /drone setup again and allow it.")


def test_payload_is_summed_from_the_pins_available_entries_only():
    p = _pins()
    want = 40 * MB + 4 * MB + 1 + len(CHROME) + len(SHELL)
    assert dk.payload_bytes(p, "linux-x86_64") == want
    q = _pins(crypto=False)
    assert dk.payload_bytes(q, "linux-x86_64") == 40 * MB + len(CHROME) + len(SHELL)
    assert dk.payload_bytes({}, "linux-x86_64") == 0


def test_card_on_linux_with_cryptography():
    p = _pins()
    size = dk.payload_bytes(p, "linux-x86_64")
    mb = math.ceil(size / MB)
    c = dk.card(p, "linux-x86_64")
    assert c["title"] == f"Download the drone kit (≈{mb} MB)?"
    assert c["size_bytes"] == size
    paras = [x for x in c["body"].split("\n\n") if x]
    assert paras == [dk.WHAT.format(mb=mb), dk.WHY, dk.WHERE, dk.LINUX_LINE]
    assert "Without Playwright the drone cannot see" in c["command"]
    assert c["title"] in c["command"] and "\n" not in c["command"]


def test_card_off_linux_without_cryptography():
    key = "windows-arm64"
    p = _pins(key=key, crypto=False)
    mb = math.ceil(dk.payload_bytes(p, key) / MB)
    paras = [x for x in dk.card(p, key)["body"].split("\n\n") if x]
    assert paras == [dk.WHAT.format(mb=mb), dk.WHY, dk.WHERE, dk.CRYPTO_LINE]


def test_card_on_the_real_pins_matches_the_mirrored_bytes():
    pins = rt.load_pins()
    for key in pins["kit"]:
        want = sum(e["size"] for e in pins["kit"][key] if "unavailable" not in e)
        want += sum(e["size"] for e in pins["browsers"][key])
        c = dk.card(pins, key)
        assert c["size_bytes"] == want
        assert c["title"] == f"Download the drone kit (≈{math.ceil(want / MB)} MB)?"
        assert (dk.CRYPTO_LINE in c["body"]) == (key in ("darwin-x86_64", "windows-arm64"))
        assert (dk.LINUX_LINE in c["body"]) == key.startswith("linux-")


# ── the browser layer ──────────────────────────────────────────────────────

def test_install_browsers_lays_out_playwrights_own_folders_marker_last(tmp_path):
    p = _pins()
    bdir = tmp_path / "browsers"
    fetch = Fetch(p, "linux-x86_64")
    assert dk.browsers_current(p, "linux-x86_64", bdir) is False
    done = dk.install_browsers(p, "linux-x86_64", bdir, fetch=fetch)
    assert sorted(done) == ["chromium-1208", "chromium_headless_shell-1208"]
    assert (bdir / "chromium-1208" / "chrome-linux" / "chrome").read_bytes() == SCRIPT
    assert (bdir / "chromium-1208" / "INSTALLATION_COMPLETE").is_file()
    assert (bdir / "chromium_headless_shell-1208" / "INSTALLATION_COMPLETE").is_file()
    assert not list(bdir.glob(".staging-*"))
    assert dk.browsers_current(p, "linux-x86_64", bdir) is True
    assert sorted(fetch.urls) == sorted(e["url"] for e in p["browsers"]["linux-x86_64"])


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX exec bit")
def test_extraction_keeps_the_exec_bit_and_the_binary_really_runs(tmp_path):
    """REAL instrument (S006): plain ZipFile.extractall drops the mode; a browser that cannot be
    exec'd is a browser that is not there. The extracted script is executed, not inspected."""
    p = _pins()
    bdir = tmp_path / "browsers"
    dk.install_browsers(p, "linux-x86_64", bdir, fetch=Fetch(p, "linux-x86_64"))
    exe = bdir / "chromium-1208" / "chrome-linux" / "chrome"
    assert os.access(exe, os.X_OK)
    out = subprocess.run([str(exe)], capture_output=True, text=True, timeout=20)
    assert out.returncode == 0 and out.stdout.strip() == "kit-alive"
    readme = bdir / "chromium-1208" / "chrome-linux" / "README"
    assert not os.access(readme, os.X_OK)


def test_a_current_browser_dir_is_not_fetched_again(tmp_path):
    p = _pins()
    bdir = tmp_path / "browsers"
    dk.install_browsers(p, "linux-x86_64", bdir, fetch=Fetch(p, "linux-x86_64"))
    again = Fetch(p, "linux-x86_64")
    assert dk.install_browsers(p, "linux-x86_64", bdir, fetch=again) == []
    assert again.urls == []


def test_a_dir_without_its_marker_is_not_current_and_is_replaced(tmp_path):
    p = _pins()
    bdir = tmp_path / "browsers"
    (bdir / "chromium-1208").mkdir(parents=True)
    (bdir / "chromium-1208" / "half-written").write_bytes(b"x")
    dk.install_browsers(p, "linux-x86_64", bdir, fetch=Fetch(p, "linux-x86_64"))
    assert not (bdir / "chromium-1208" / "half-written").exists()
    assert (bdir / "chromium-1208" / "INSTALLATION_COMPLETE").is_file()


def test_a_browser_checksum_mismatch_refuses_and_leaves_no_dir(tmp_path):
    p = _pins()
    bdir = tmp_path / "browsers"
    bad = p["browsers"]["linux-x86_64"][1]
    fetch = Fetch(p, "linux-x86_64", override={bad["url"]: b"TAMPERED"})
    with pytest.raises(rt.RuntimeRefusal) as exc:
        dk.install_browsers(p, "linux-x86_64", bdir, fetch=fetch)
    assert str(exc.value) == (f"The browser chromium-headless-shell did not match its checksum "
                              f"(expected {bad['sha256'][:12]}, got {_sha(b'TAMPERED')[:12]}).")
    assert not (bdir / "chromium_headless_shell-1208").exists()
    assert not list(bdir.glob(".staging-*"))


def test_no_browsers_pinned_for_the_key_is_current_and_installs_nothing(tmp_path):
    assert dk.browsers_current({}, "linux-x86_64", tmp_path) is True
    assert dk.install_browsers({}, "linux-x86_64", tmp_path, fetch=lambda u: 1 / 0) == []


# ── the launch probe ───────────────────────────────────────────────────────

class ProbeRun:
    def __init__(self, rc=0, stderr="", exc=None):
        self.rc, self.stderr, self.exc, self.calls = rc, stderr, exc, []

    def __call__(self, argv, **kw):
        self.calls.append((list(argv), kw))
        if self.exc:
            raise self.exc
        return subprocess.CompletedProcess(argv, self.rc, stdout="", stderr=self.stderr)


def test_probe_ok_runs_the_runtime_python_headless_with_the_store(tmp_path):
    run = ProbeRun()
    assert dk.launch_probe("/rt/python3", tmp_path, run=run) == "ok"
    argv, kw = run.calls[0]
    assert argv[0] == "/rt/python3" and argv[1] == "-c"
    assert "chromium.launch" in argv[2] and "about:blank" in argv[2]
    assert kw["env"]["PLAYWRIGHT_BROWSERS_PATH"] == str(tmp_path)
    assert kw["timeout"] == 60


def test_probe_names_the_missing_system_library():
    err = ("Traceback (most recent call last):\n  File ...\n"
           "playwright._impl._errors.Error: BrowserType.launch: Target page, context or browser has been closed\n"
           "/x/chromium_headless_shell-1208/chrome-linux/headless_shell: error while loading shared "
           "libraries: libnss3.so: cannot open shared object file: No such file or directory\n")
    assert dk.launch_probe("/rt/python3", "/b", run=ProbeRun(rc=1, stderr=err)) == \
        "cannot launch: missing system library libnss3.so"


def test_probe_otherwise_reports_the_exception_line():
    """The first line shaped like a Python exception (`<dotted>Error: ...` / `...Exception: ...`);
    Playwright prints a call log and a box AFTER it, so the last line is not the reason."""
    err = ("Traceback (most recent call last):\n  File ...\n"
           "playwright._impl._errors.Error: BrowserType.launch: Executable doesn't exist at /b/x\n"
           "\u2554\u2550\u2550\u2557\n\u2551 Looks like Playwright was just installed \u2551\n\u255a\u2550\u2550\u255d\n")
    assert dk.launch_probe("/rt/python3", "/b", run=ProbeRun(rc=1, stderr=err)) == \
        "cannot launch: playwright._impl._errors.Error: BrowserType.launch: Executable doesn't exist at /b/x"
    plain = "Traceback (most recent call last):\n  File ...\nRuntimeError: no display\n"
    assert dk.launch_probe("/rt/python3", "/b", run=ProbeRun(rc=1, stderr=plain)) == \
        "cannot launch: RuntimeError: no display"
    odd = "something odd\nfinal words\n"
    assert dk.launch_probe("/rt/python3", "/b", run=ProbeRun(rc=1, stderr=odd)) == \
        "cannot launch: final words"


def test_probe_timeout_and_missing_interpreter():
    t = ProbeRun(exc=subprocess.TimeoutExpired(["x"], 60))
    assert dk.launch_probe("/rt/python3", "/b", run=t) == "cannot launch: timed out after 60 s"
    assert dk.launch_probe(None, "/b", run=ProbeRun()) == "missing"
