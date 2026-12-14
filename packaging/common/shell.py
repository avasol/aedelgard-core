#!/usr/bin/env python3
"""Aedelgard Shell — the signed bootstrapper.

THIS FILE IS THE ONLY THING THAT NEEDS TO BE SIGNED.

It is baked into the frozen PyInstaller exe (.msix). Its job is:
  1. Resolve the user data dir.
  2. Fetch the latest Mind bundle from S3 and verify its SHA-256.
  3. Unpack the Mind into <data_dir>/mind/ if it is newer than what is
     already there.
  4. Insert <data_dir>/mind/ at sys.path[0] so the Mind's body_launch,
     harness, and tower modules shadow the frozen fallbacks.
  5. Call body_launch.main() — Mind's version if present, frozen fallback
     otherwise.

The Mind (harness/, tower/, config/, body_launch.py, main.py, …) is a plain
zip uploaded to S3 on every feature cut with ZERO signing cost. Changes to
the Mind never require a new signed build. Only changes to THIS file, the
Python runtime, native compiled deps (chromadb, webview, cryptography, …),
or the MSIX manifest need a new signed MSIX.

This file MUST stay minimal and stable. No business logic. No imports at
module scope beyond the stdlib. No side effects before main().
"""

# ── Imports (stdlib only — no third-party at module scope) ──────────────────
import hashlib
import io
import json
import logging
import multiprocessing
import os
import sys
import urllib.request
import zipfile
from pathlib import Path

# ── Constants ────────────────────────────────────────────────────────────────
MANIFEST_URL = "https://aedelgard-minds.s3.eu-north-1.amazonaws.com/manifest.json"
MANIFEST_TIMEOUT_SEC = 8
DOWNLOAD_TIMEOUT_SEC = 120
MIND_VERSION_FILE = ".version"
_TRUTHY_FLAGS = ("1", "true", "yes")

log = logging.getLogger("aedelgard.shell")


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in _TRUTHY_FLAGS


# ── User data dir (inlined — no dep on body_launch) ─────────────────────────
def _data_dir() -> Path:
    home = Path.home()
    if sys.platform == "darwin":
        d = home / "Library" / "Application Support" / "Aedelgard"
    elif os.name == "nt":
        d = Path(os.environ.get("APPDATA", str(home))) / "Aedelgard"
    else:
        d = Path(os.environ.get("XDG_DATA_HOME",
                                str(home / ".local" / "share"))) / "aedelgard"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ── Mind updater ────────────────────────────────────────────────────────────
def _update_mind(data_dir: Path) -> Path | None:
    """Fetch + verify + unpack a newer Mind bundle from S3.

    Returns the path to the Mind dir (whether updated or pre-existing), or
    None if no Mind is available at all (offline on very first run).

    Never raises — a failed update is silently logged and the caller falls
    back to the frozen Mind bundled inside the Shell.
    """
    mind_dir = data_dir / "mind"
    version_file = mind_dir / MIND_VERSION_FILE
    local_version = version_file.read_text(encoding="utf-8").strip() \
        if version_file.exists() else ""

    if _env_flag("AEDELGARD_NO_SELF_UPDATE") or _env_flag("AEDELGARD_OFFLINE"):
        log.info(
            "Shell: mind self-update skipped (AEDELGARD_NO_SELF_UPDATE/AEDELGARD_OFFLINE) — using existing mind %s",
            local_version or "(none)",
        )
        return mind_dir if mind_dir.exists() else None

    try:
        with urllib.request.urlopen(MANIFEST_URL, timeout=MANIFEST_TIMEOUT_SEC) as resp:
            manifest = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        log.info("Shell: manifest fetch skipped (%s) — using existing mind %s",
                 e, local_version or "(none)")
        return mind_dir if mind_dir.exists() else None

    remote_version = manifest.get("version", "")
    if not remote_version:
        log.warning("Shell: manifest has no 'version' — skipping update")
        return mind_dir if mind_dir.exists() else None

    if remote_version == local_version and mind_dir.exists():
        log.debug("Shell: mind is current (%s)", local_version)
        return mind_dir

    # ── download ────────────────────────────────────────────────────────
    url = manifest.get("url")
    expected_sha = manifest.get("sha256", "").lower()
    if not url:
        log.warning("Shell: manifest missing 'url' — skipping update")
        return mind_dir if mind_dir.exists() else None

    log.info("Shell: updating mind %s → %s", local_version or "(none)", remote_version)
    try:
        with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT_SEC) as resp:
            data = resp.read()
    except Exception as e:
        log.warning("Shell: mind download failed (%s) — keeping %s",
                    e, local_version or "frozen fallback")
        return mind_dir if mind_dir.exists() else None

    # ── verify ──────────────────────────────────────────────────────────
    actual_sha = hashlib.sha256(data).hexdigest()
    if expected_sha and actual_sha != expected_sha:
        log.warning("Shell: mind sha256 mismatch (expected %s, got %s) — "
                    "refusing to install", expected_sha[:16], actual_sha[:16])
        return mind_dir if mind_dir.exists() else None

    # ── unpack to a staging dir, then atomic-rename ──────────────────────
    # Never leave mind_dir in a partial state: unpack to mind_dir.tmp, then
    # swap. If the swap fails for any reason, the old mind_dir is untouched.
    staging = data_dir / "mind.tmp"
    try:
        if staging.exists():
            import shutil
            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            zf.extractall(staging)
        (staging / MIND_VERSION_FILE).write_text(remote_version, encoding="utf-8")
        # Atomic replace: remove old, rename staging into place.
        if mind_dir.exists():
            import shutil
            shutil.rmtree(mind_dir)
        staging.rename(mind_dir)
        log.info("Shell: mind updated to %s (%d bytes)", remote_version, len(data))
    except Exception as e:
        log.warning("Shell: mind unpack failed (%s) — keeping previous mind", e)
        try:
            import shutil
            if staging.exists():
                shutil.rmtree(staging)
        except Exception:
            pass
        return mind_dir if mind_dir.exists() else None

    return mind_dir


# ── Main ────────────────────────────────────────────────────────────────────
def main() -> None:
    # Tell the body we hand off to that this Shell understands --run-mcp, so
    # MCP extensions may run as separate programs (SPEC_extensions.md §13.6).
    os.environ["AEDELGARD_SHELL_RUN_MCP"] = "1"
    data_dir = _data_dir()

    # THE ANCHORED TRUST ROOT: a frozen bundle inherits the BUILDER's OpenSSL
    # cert path, which does not exist on the user's machine — so the manifest
    # fetch below would die with CERTIFICATE_VERIFY_FAILED before the Mind can
    # ever arrive (2026-09-30, the iMac). Anchor BEFORE any network call.
    try:
        from harness.tls_trust import anchor_tls
        anchor_tls()
    except Exception:
        pass

    # Minimal pre-logging (before body_launch sets up the real log handler).
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    mind_dir = _update_mind(data_dir)

    # Insert the Mind dir at the FRONT of sys.path so the Mind's modules
    # shadow the identical frozen fallbacks inside the Shell's PYZ archive.
    # If mind_dir is None (offline first run), the frozen fallbacks handle it.
    if mind_dir is not None and mind_dir.exists():
        mind_str = str(mind_dir)
        if mind_str not in sys.path:
            sys.path.insert(0, mind_str)
        _forget_frozen_packages()
        log.info("Shell: mind path inserted (%s)", mind_dir)

    # Hand off to the Mind (or the frozen fallback with the same name).
    # The import resolves the Mind's body_launch.py first (via sys.path above),
    # or falls back to the frozen copy if the Mind dir is absent.
    import body_launch  # noqa: E402
    body_launch.main()


# THE SHADOW THAT WASN'T (2026-10-02). anchor_tls() above imports
# harness.tls_trust from the frozen PYZ BEFORE the Mind path exists. Python then
# caches the `harness` PACKAGE with its __path__ inside the PYZ, and every
# later `import harness.x` resolves through that cached package, never through
# sys.path. So from v0.26.3 (when the anchor arrived) every Mac and Linux shell
# ran its OWN frozen harness: Mind updates changed the version label and the
# top-level modules (body_launch, main), but not one line of harness/.
# Field Mac showed 1.27.28 while running 1.27.27's homecoming. Forget the
# frozen packages once the Mind path is in front, so they re-resolve from the
# Mind. The TLS anchor survives this: it set process environment, not module
# state.
_MIND_PACKAGES = ("harness", "tower")


def _forget_frozen_packages() -> list:
    dropped = [n for n in list(sys.modules)
               if n.split(".", 1)[0] in _MIND_PACKAGES]
    for n in dropped:
        del sys.modules[n]
    return dropped


# ── Entry point guard ────────────────────────────────────────────────────────
if __name__ == "__main__":
    # PyInstaller discipline: any bundled lib using multiprocessing 'spawn'
    # re-executes THIS frozen exe once per worker. freeze_support() catches
    # that and exits early — MUST run before anything else.
    multiprocessing.freeze_support()

    # A windowed (console-less) exe has sys.stdin = None; multiprocessing's
    # spawn machinery (and some libs) require a real file handle.
    if sys.stdin is None:
        try:
            sys.stdin = open(os.devnull, "r")
        except Exception:
            pass

    # --run-mcp <mind_root> <server>: this Shell is acting as the interpreter
    # for an MCP extension's server file (SPEC_extensions.md §13.6). Run that
    # file as a script and exit — never boot, never update, never touch the
    # network. This must come before main().
    if len(sys.argv) >= 4 and sys.argv[1] == "--run-mcp":
        mind_root, server = sys.argv[2], sys.argv[3]
        if mind_root and os.path.isdir(mind_root) and mind_root not in sys.path:
            sys.path.insert(0, mind_root)
        _forget_frozen_packages()
        sys.argv = [server]
        import runpy
        runpy.run_path(server, run_name="__main__")
        sys.exit(0)

    try:
        main()
    except Exception:
        import traceback
        try:
            crash = _data_dir() / "shell-crash.log"
            crash.write_text(traceback.format_exc(), encoding="utf-8")
            log.error("Shell FATAL — traceback written to %s", crash)
        except Exception:
            pass
        raise
