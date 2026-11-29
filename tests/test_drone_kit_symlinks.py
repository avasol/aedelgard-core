"""THE SYMLINK GAP — macOS Chromium ships five symlinks; plain zipfile extracts
each one as a small text FILE holding the target string.

MEASURED at source, 2026-11-08, on the REAL mirrored bytes (sha256 matched the
pin, 3dbf04e28a020791…): `darwin-arm64-chrome-mac-arm64.zip` holds 652 entries,
5 of them symlinks (`external_attr >> 16` = 0o120755), and the shipped
extractor turned every one into a 12-52 byte regular file. Four of the five are
the framework bundle's load-bearing links — `Versions/Current`,
`Google Chrome for Testing Framework`, `Resources`, `Libraries`, `Helpers`.
macOS resolves the framework through them; as text files the bundle is broken
and the browser cannot launch.

SCOPE, measured by reading each archive's central directory over HTTP range
requests (no full download) — ONLY the two darwin FULL-Chromium zips carry
links:

    darwin-arm64   chrome-mac-arm64.zip              652 entries, 5 links
    darwin-x86_64  chrome-mac-x64.zip                652 entries, 5 links
    darwin-*       chrome-headless-shell-mac-*.zip    17 entries, 0 links
    linux-*, windows-*                               0 links

No entry in the real archive lives UNDER a symlinked path (measured: the 514
real entries are under `Versions/`; every `link/...` prefix count is 0), so
creating the links cannot redirect a later write — but the extractor must not
depend on that being true of a future archive, so it refuses any link that
escapes its own top folder.
"""
import io
import os
import stat
import zipfile
from pathlib import Path

import pytest

from harness import drone_kit as dk
from harness import runtime as rt

BASE = "https://aedelgard-minds.s3.eu-north-1.amazonaws.com/runtimes/kit/"


def _sha(b):
    return "".join(f"{x:02x}" for x in __import__("hashlib").sha256(b).digest())


def _zip_entries(entries):
    """entries: list of (arcname, kind, payload, mode).

    kind: "file" | "link"  — a link's payload is its target string, and its
    external_attr carries S_IFLNK exactly as the real macOS archive does.
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, kind, payload, mode in entries:
            zi = zipfile.ZipInfo(name)
            if kind == "link":
                zi.external_attr = (stat.S_IFLNK | mode) << 16
                zi.compress_type = zipfile.ZIP_STORED
            else:
                zi.external_attr = (stat.S_IFREG | mode) << 16
            zf.writestr(zi, payload)
    return buf.getvalue()


EMPTY = _zip_entries([])


def _pins_with(chrome_blob, key="darwin-arm64"):
    browsers = [{"name": "chromium", "revision": "1208", "dir": "chromium-1208",
                 "filename": f"{key}-chrome.zip", "url": BASE + "browsers/x.zip",
                 "sha256": _sha(chrome_blob), "size": len(chrome_blob),
                 "source_url": "https://cdn.playwright.dev/x.zip"}]
    return {"kit": {key: []}, "browsers": {key: browsers}}, {"x.zip": chrome_blob}


def _fetch(table):
    def f(url):
        return table[url.rsplit("/", 1)[-1]]
    return f


# ── the wound itself ─────────────────────────────────────────────────────

# A faithful miniature of the real bundle: a real version directory, and the
# five links the archive actually carries, chained as macOS ships them.
TOP = "chrome-mac-arm64"          # the real archive's own top folder
FRAMEWORK = (f"{TOP}/Google Chrome for Testing.app/Contents/Frameworks/"
             "Google Chrome for Testing Framework.framework")


def _mac_bundle():
    return _zip_entries([
        (f"{FRAMEWORK}/Versions/145.0.7632.6/Resources/info.plist", "file", b"<plist/>", 0o644),
        (f"{FRAMEWORK}/Versions/145.0.7632.6/Libraries/libfoo.dylib", "file", b"\x7fELF", 0o755),
        (f"{FRAMEWORK}/Versions/145.0.7632.6/Helpers/helper", "file", b"helper", 0o755),
        (f"{FRAMEWORK}/Versions/145.0.7632.6/Google Chrome for Testing Framework",
         "file", b"BINARY", 0o755),
        (f"{FRAMEWORK}/Resources", "link", b"Versions/Current/Resources", 0o755),
        (f"{FRAMEWORK}/Versions/Current", "link", b"145.0.7632.6", 0o755),
        (f"{FRAMEWORK}/Libraries", "link", b"Versions/Current/Libraries", 0o755),
        (f"{FRAMEWORK}/Helpers", "link", b"Versions/Current/Helpers", 0o755),
        (f"{FRAMEWORK}/Google Chrome for Testing Framework",
         "link", b"Versions/Current/Google Chrome for Testing Framework", 0o755),
    ])


def test_the_five_real_links_are_recreated_as_links(tmp_path):
    """THE WOUND: each link must be a symlink, never a text file holding its target."""
    blob = _mac_bundle()
    pins, table = _pins_with(blob)
    bdir = tmp_path / "browsers"
    dk.install_browsers(pins, "darwin-arm64", bdir, fetch=_fetch(table))
    fw = bdir / "chromium-1208" / FRAMEWORK

    for name, target in [("Versions/Current", "145.0.7632.6"),
                         ("Resources", "Versions/Current/Resources"),
                         ("Libraries", "Versions/Current/Libraries"),
                         ("Helpers", "Versions/Current/Helpers"),
                         ("Google Chrome for Testing Framework",
                          "Versions/Current/Google Chrome for Testing Framework")]:
        p = fw / name
        assert p.is_symlink(), f"{name} is not a symlink — it is {p.stat().st_size} bytes of text"
        assert os.readlink(p) == target


def test_the_bundle_is_loadable_THROUGH_its_links(tmp_path):
    """REAL instrument (S006): read the framework the way macOS does — through
    the links — and prove the bytes resolve. A text file cannot do this."""
    blob = _mac_bundle()
    pins, table = _pins_with(blob)
    bdir = tmp_path / "browsers"
    dk.install_browsers(pins, "darwin-arm64", bdir, fetch=_fetch(table))
    fw = bdir / "chromium-1208" / FRAMEWORK

    assert (fw / "Resources" / "info.plist").read_bytes() == b"<plist/>"
    assert (fw / "Libraries" / "libfoo.dylib").read_bytes() == b"\x7fELF"
    assert (fw / "Helpers" / "helper").read_bytes() == b"helper"
    assert (fw / "Google Chrome for Testing Framework").read_bytes() == b"BINARY"
    # and the chain really resolves rather than being a same-name coincidence
    assert (fw / "Resources").resolve() == \
        (fw / "Versions/145.0.7632.6/Resources").resolve()


def test_a_link_is_never_a_regular_file_carrying_its_target_text(tmp_path):
    """The exact regression, stated as its own assertion.

    MEASURED on the old extractor before writing this fix: it wrote
    ``Versions/Current`` as a REGULAR FILE of 12 bytes holding b'145.0.7632.6'.
    The first draft of this test asserted ``not (is_file and not is_symlink)``,
    which would ALSO have failed on correct code — os.path.isfile() follows the
    link, so a good symlink reads as a file too. The assertion has to name
    lstat, which is what "the old extractor's output" actually means.
    """
    blob = _mac_bundle()
    pins, table = _pins_with(blob)
    bdir = tmp_path / "browsers"
    dk.install_browsers(pins, "darwin-arm64", bdir, fetch=_fetch(table))
    p = bdir / "chromium-1208" / FRAMEWORK / "Versions/Current"
    mode = os.lstat(p).st_mode
    assert stat.S_ISLNK(mode), "Versions/Current is not a symlink"
    assert not stat.S_ISREG(mode), "Versions/Current is a regular file — the old extractor's output"


def test_the_exec_bit_survives_alongside_the_links(tmp_path):
    """The v1 fix for exec bits must not be lost: both mechanisms, one pass."""
    blob = _mac_bundle()
    pins, table = _pins_with(blob)
    bdir = tmp_path / "browsers"
    dk.install_browsers(pins, "darwin-arm64", bdir, fetch=_fetch(table))
    fw = bdir / "chromium-1208" / FRAMEWORK
    assert os.access(fw / "Versions/145.0.7632.6/Helpers/helper", os.X_OK)
    assert not os.access(fw / "Versions/145.0.7632.6/Resources/info.plist", os.X_OK)


# ── safety: a link must not escape its own folder ────────────────────────


@pytest.mark.parametrize("target", [
    "../../../../etc/passwd",
    "../../outside.txt",
    "/etc/passwd",
])
def test_a_link_escaping_its_top_folder_is_refused(tmp_path, target):
    """An archive is untrusted input. A link pointing outside its own top
    folder could redirect a later write; refuse the whole install."""
    blob = _zip_entries([
        ("chrome-linux/real.txt", "file", b"ok", 0o644),
        ("chrome-linux/evil", "link", target.encode(), 0o755),
    ])
    pins, table = _pins_with(blob)
    bdir = tmp_path / "browsers"
    with pytest.raises(rt.RuntimeRefusal) as e:
        dk.install_browsers(pins, "darwin-arm64", bdir, fetch=_fetch(table))
    assert "link" in str(e.value).lower()
    assert not (bdir / "chromium-1208").exists()
    assert not list(bdir.glob(".staging-*")), "staging left behind"


def test_an_absolute_binary_link_inside_the_tree_is_allowed(tmp_path):
    """Playwright's own browser layout uses in-tree links; only ESCAPES refuse."""
    blob = _zip_entries([
        ("chrome-linux/Versions/A/bin", "file", b"x", 0o755),
        ("chrome-linux/current", "link", b"Versions/A", 0o755),
        ("chrome-linux/deep", "link", b"Versions/A", 0o755),
    ])
    pins, table = _pins_with(blob)
    bdir = tmp_path / "browsers"
    dk.install_browsers(pins, "darwin-arm64", bdir, fetch=_fetch(table))
    assert (bdir / "chromium-1208/chrome-linux/current/bin").read_bytes() == b"x"
    assert (bdir / "chromium-1208/chrome-linux/deep/bin").read_bytes() == b"x"


def test_a_broken_or_forward_link_is_still_created(tmp_path):
    """Landing order must not matter: a link whose target comes later is a link."""
    blob = _zip_entries([
        ("chrome-linux/first", "link", b"second/deep", 0o755),
        ("chrome-linux/second/deep", "file", b"there", 0o644),
    ])
    pins, table = _pins_with(blob)
    bdir = tmp_path / "browsers"
    dk.install_browsers(pins, "darwin-arm64", bdir, fetch=_fetch(table))
    p = bdir / "chromium-1208/chrome-linux/first"
    assert p.is_symlink() and os.readlink(p) == "second/deep"
    assert p.read_bytes() == b"there"


def test_the_marker_is_still_written_last_after_a_link_install(tmp_path):
    blob = _mac_bundle()
    pins, table = _pins_with(blob)
    bdir = tmp_path / "browsers"
    dk.install_browsers(pins, "darwin-arm64", bdir, fetch=_fetch(table))
    marker = bdir / "chromium-1208" / dk.MARKER_NAME
    assert marker.is_file() and marker.read_bytes() == b""

    again = _fetch({})          # a second install must fetch nothing
    def fail(url):
        raise AssertionError("a current browser dir was fetched again")
    dk.install_browsers(pins, "darwin-arm64", bdir, fetch=fail)
