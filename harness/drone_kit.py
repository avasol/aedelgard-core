"""The drone kit consent card and browser layer (planner-written).

Constants are the exact sentences asserted by the acceptance tests.
Functions operate on the pins structure and the browser store.
"""
from __future__ import annotations

import hashlib
import io
import math
import os
import re
import shutil
import stat
import subprocess
import zipfile
from pathlib import Path, PurePosixPath

from . import runtime


# ─── constants (the owner's words) ────────────────────────────────────────────

WHAT = (
    "Aedelgard will download Playwright and its Chromium browser, plus cryptography, "
    "from Aedelgard's own servers ({mb} MB). Each file is checked against a pinned "
    "fingerprint before it is installed."
)
WHY = (
    "Without Playwright the drone cannot see. It can write and test code, but it "
    "cannot open a web page, take a screenshot, or check in a real browser that what "
    "it built looks and works right."
)
WHERE = (
    "It installs once into this body's own Python and browser store, and every drone "
    "job uses it. Nothing is installed system-wide."
)
LINUX_LINE = (
    "Chromium may also need system libraries that Aedelgard cannot install; "
    "if so, setup will name them."
)
CRYPTO_LINE = "cryptography is not available for this platform and will be skipped."
DENIED = (
    "The drone kit was not installed: the drone cannot see web pages until you "
    "run /drone setup again and allow it."
)

MB = 1_000_000
MARKER_NAME = "INSTALLATION_COMPLETE"


# ─── internal helpers ──────────────────────────────────────────────────────────

def _kit(pins: dict, key: str) -> list[dict]:
    return pins.get("kit", {}).get(key, [])


def _browsers(pins: dict, key: str) -> list[dict]:
    return pins.get("browsers", {}).get(key, [])


# ─── public API ────────────────────────────────────────────────────────────────

def payload_bytes(pins: dict, key: str) -> int:
    """Sum of ``size`` of every available kit wheel + browser zip for the key."""
    total = 0
    for entry in _kit(pins, key):
        if "unavailable" not in entry:
            total += entry.get("size", 0)
    for entry in _browsers(pins, key):
        total += entry.get("size", 0)
    return total


def card(pins: dict, key: str) -> dict:
    """Build the consent card for the given key."""
    size = payload_bytes(pins, key)
    mb = math.ceil(size / MB)

    paras = [WHAT.format(mb=mb), WHY, WHERE]

    if key.startswith("linux-"):
        paras.append(LINUX_LINE)

    # Add CRYPTO_LINE if any kit entry has 'unavailable' and name == 'cryptography'
    for entry in _kit(pins, key):
        if entry.get("name") == "cryptography" and "unavailable" in entry:
            paras.append(CRYPTO_LINE)
            break

    title = f"Download the drone kit (≈{mb} MB)?"
    body = "\n\n".join(paras)
    command = f"{title} {WHY}"

    return {
        "title": title,
        "body": body,
        "size_bytes": size,
        "command": command,
    }


def browsers_current(pins: dict, key: str, browsers_dir: Path) -> bool:
    """True iff every browser entry for the key has its marker file."""
    entries = _browsers(pins, key)
    bdir = Path(browsers_dir)
    return all((bdir / entry["dir"] / MARKER_NAME).is_file() for entry in entries)


def install_browsers(
    pins: dict,
    key: str,
    browsers_dir: Path,
    fetch=None,
) -> list[str]:
    """Install missing browsers for the key. Returns list of dir names installed."""
    if fetch is None:
        fetch = runtime._default_fetch

    entries = _browsers(pins, key)
    bdir = Path(browsers_dir)
    installed_dirs = []

    for entry in entries:
        final_dir = bdir / entry["dir"]
        marker = final_dir / MARKER_NAME
        if marker.is_file():
            continue  # already installed

        # Fetch the archive
        blob = fetch(entry["url"])

        # Verify checksum
        expected = entry["sha256"]
        got = hashlib.sha256(blob).hexdigest()
        if got != expected:
            # Clean up any staging dir before refusing
            staging = bdir / f".staging-{entry['dir']}"
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)
            raise runtime.RuntimeRefusal(
                f"The browser {entry['name']} did not match its checksum "
                f"(expected {expected[:12]}, got {got[:12]})."
            )

        # Extract into staging
        staging = bdir / f".staging-{entry['dir']}"
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True, exist_ok=True)

        _extract_zip(blob, staging)

        # Replace final dir atomically
        if final_dir.exists():
            shutil.rmtree(final_dir, ignore_errors=True)
        final_dir.parent.mkdir(parents=True, exist_ok=True)
        os.replace(staging, final_dir)

        # Write marker LAST
        marker.write_bytes(b"")

        installed_dirs.append(entry["dir"])

    return installed_dirs


# ─── extraction: modes, and the symlinks macOS Chromium ships ────────────────

def _extract_zip(blob: bytes, staging: Path) -> None:
    """Extract a browser archive into ``staging``, restoring UNIX modes and
    recreating symbolic links.

    Plain ``ZipFile.extract`` fails on BOTH counts, and each failure is silent:

    - **Modes.** It drops the permission bits, so a browser binary arrives
      without its exec bit — a browser that cannot be run. (Fixed 2026-11-06.)
    - **Symlinks.** A member with ``S_IFLNK`` in ``external_attr >> 16`` is a
      LINK whose payload is its target string. ``extract`` writes that string
      as a small regular file. MEASURED 2026-11-08 on the real mirrored
      archive (``darwin-arm64-chrome-mac-arm64.zip``, sha256 matched the pin):
      5 links, each becoming a 12-52 byte text file, four of them the framework
      bundle's load-bearing links (``Versions/Current``, ``Resources``,
      ``Libraries``, ``Helpers``, ``Google Chrome for Testing Framework``).
      macOS resolves the framework THROUGH those links, so the bundle was
      broken and the browser could not launch. (Fixed here.)

    Ordering is deliberately two passes: links FIRST, then files. Nothing in
    the real archive lives under a symlinked path (measured: the 514 real
    entries are under ``Versions/``; every ``<link>/...`` prefix count is 0),
    but a link created before the tree it points into would be written through
    by a later member, which is the one mistake that escapes ``staging``.

    A link that escapes its own top folder is refused: an archive is untrusted
    input, and a link is a redirect.
    """
    with zipfile.ZipFile(io.BytesIO(blob), "r") as zf:
        infos = zf.infolist()
        top = _top_folder(infos)
        links = [i for i in infos if stat.S_ISLNK(i.external_attr >> 16)]
        files = [i for i in infos if not stat.S_ISLNK(i.external_attr >> 16)]

        for info in links:
            target = zf.read(info).decode("utf-8", "surrogateescape")
            if _link_escapes(info.filename, target, top):
                shutil.rmtree(staging, ignore_errors=True)
                raise runtime.RuntimeRefusal(
                    f"The browser archive contains a symbolic link that escapes "
                    f"its own folder ({info.filename} -> {target}); refusing to "
                    f"install it."
                )
            dest = staging / info.filename
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.is_symlink() or dest.exists():
                dest.unlink()
            os.symlink(target, dest)

        for info in files:
            zf.extract(info, staging)
            mode = (info.external_attr >> 16) & 0o777
            if mode:
                extracted = staging / info.filename
                if extracted.exists():          # follows a link, as it should
                    os.chmod(extracted, mode)


def _top_folder(infos: list) -> str:
    """The archive's own top-level folder, read from its members.

    NOT the install directory: Playwright installs a darwin archive into
    ``chromium-1208/`` while the archive's own top folder is
    ``chrome-mac-arm64/`` (measured). Deriving it from the members is what
    makes the escape check below correct for the REAL archive — using the
    install dir would refuse the genuine macOS links, whose paths do not begin
    with it.
    """
    for info in infos:
        name = info.filename.strip("/")
        if "/" in name:
            return name.split("/", 1)[0]
    return ""



def _link_escapes(name: str, target: str, top: str) -> bool:
    """True when creating ``name -> target`` would leave the archive's own tree.

    ``top`` is the top folder of the archive (the map key Playwright installs
    under). An absolute target is refused. A relative one is resolved from the
    link's own directory and must stay inside ``top`` — which is what allows
    ``Versions/Current -> 145.0.7632.6`` while refusing ``../..`` climbs.
    """
    if target.startswith("/") or (len(target) > 1 and target[1] == ":"):
        return True
    base = PurePosixPath(top)
    resolved = PurePosixPath(name).parent
    for part in target.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            resolved = resolved.parent
        else:
            resolved = resolved / part
    for part in resolved.parts:
        if part == "..":
            return True
    return not (resolved == base or base in resolved.parents)

def launch_probe(exe: str | None, browsers_dir: Path, run=subprocess.run) -> str:
    """Run a headless Chromium probe via the runtime's Python.

    Returns 'ok', 'missing', or a 'cannot launch: ...' reason.
    """
    if not exe:
        return "missing"

    # The probe script - must contain 'chromium.launch' and 'about:blank'
    script = (
        "from playwright.sync_api import sync_playwright\n"
        "with sync_playwright() as p:\n"
        "    b = p.chromium.launch(headless=True)\n"
        "    pg = b.new_page()\n"
        "    pg.goto('about:blank')\n"
        "    b.close()"
    )

    env = dict(os.environ, PLAYWRIGHT_BROWSERS_PATH=str(browsers_dir))

    try:
        r = run([exe, "-c", script], capture_output=True, text=True, timeout=60, env=env)
    except subprocess.TimeoutExpired:
        return "cannot launch: timed out after 60 s"

    if r.returncode == 0:
        return "ok"

    err = (r.stderr or "") + (r.stdout or "")

    # Check for missing system library
    m = re.search(r"error while loading shared libraries: ([^:\s]+)", err)
    if m:
        return f"cannot launch: missing system library {m.group(1)}"

    # Find first line matching Python exception pattern
    for line in err.splitlines():
        line = line.strip()
        if re.match(r"^[A-Za-z_][\w.]*(Error|Exception)\b: ", line):
            return f"cannot launch: {line}"

    # Fall back to last non-empty line
    for line in reversed(err.splitlines()):
        line = line.strip()
        if line:
            return f"cannot launch: {line}"

    return "cannot launch: unknown error"