"""update_check.py — non-blocking Mind update checker.

Checks the S3 manifest once per session (cached 30 minutes) and reports
whether a newer Mind version is available. Called at the start of each
agent turn so the user is never left wondering why nothing changed after
they updated a profile or config.

Design principles:
  - Non-blocking: check runs in a background thread; result cached in memory.
    Zero added latency to any response.
  - Once per 30 minutes: not once per keystroke. Spammy notifications are
    worse than no notification.
  - Fails silently: network error, bad JSON, timeout → no notification.
    Never break a turn because S3 was unreachable.
  - Honest: only notifies when running_version != remote_version AND
    running_version is actually known (no false positives on dev installs
    where .version doesn't exist).
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Optional

log = logging.getLogger("aedelgard.body")

MANIFEST_URL = (
    "https://aedelgard-minds.s3.eu-north-1.amazonaws.com/mind-manifest.json"
)
_CHECK_INTERVAL = 1800.0   # 30 minutes
_FETCH_TIMEOUT  = 6.0      # never stall a turn for longer than this

# ── In-process state (module-level singleton) ────────────────────────────────
_lock           = threading.Lock()
# None means "never checked" — NOT 0.0, or cold-boot machines whose monotonic
# uptime is smaller than _CHECK_INTERVAL would be blinded for 30 minutes.
_last_check_ts: Optional[float] = None
_remote_version: Optional[str] = None
_notified_version: Optional[str] = None   # version we've already told the user about
_in_flight: bool = False                  # single-flight guard for the fetch thread


def _default_data_dir() -> Path:
    """body_launch.user_data_dir() equivalent — kept import-free so this module
    works in Galadriel-public too (it will simply find no .version)."""
    import sys as _sys, os as _os
    home = Path.home()
    if _sys.platform == "darwin":
        return home / "Library" / "Application Support" / "Aedelgard"
    if _os.name == "nt":
        return Path(_os.environ.get("APPDATA", home)) / "Aedelgard"
    return Path(_os.environ.get(
        "XDG_DATA_HOME", home / ".local" / "share")) / "aedelgard"


def _read_local_version(data_dir: Optional[Path] = None) -> str:
    """Read <data>/mind/.version — written by the tray's _check_update()."""
    try:
        if data_dir is None:
            data_dir = _default_data_dir()
        v = (data_dir / "mind" / ".version").read_text(encoding="utf-8").strip()
        return v
    except Exception:
        return ""


def _fetch_manifest() -> Optional[dict]:
    """Fetch the manifest. Never raises; None on any failure."""
    try:
        import urllib.request as _ur, json as _j
        with _ur.urlopen(MANIFEST_URL, timeout=_FETCH_TIMEOUT) as r:
            data = _j.loads(r.read())
        return data if isinstance(data, dict) else None
    except Exception as e:
        log.debug("update_check: manifest fetch failed: %s", e)
        return None


def _fetch_remote_version() -> Optional[str]:
    """Fetch the manifest and return the remote version string. Never raises."""
    data = _fetch_manifest() or {}
    return (data.get("version") or "").strip() or None


def urgent_notice(data_dir: Optional[Path], manifest) -> Optional[dict]:
    """Raise an ``urgent_update`` notice when the manifest demands one.

    THE QUIET WINDOW (2026-10-25): the only popup a release may cause. Fires
    when the manifest has ``"urgent": true``, a non-empty ``"urgent_reason"``,
    and a ``version`` that differs from the local ``<data>/mind/.version``
    (the local version must be KNOWN). Deduped by ``urgent:<version>``.
    Never raises.
    """
    try:
        if not isinstance(manifest, dict):
            return None
        if manifest.get("urgent") is not True:
            return None
        reason = str(manifest.get("urgent_reason") or "").strip()
        if not reason:
            return None
        remote = str(manifest.get("version") or "").strip()
        local = _read_local_version(Path(data_dir) if data_dir is not None else None)
        if not remote or not local or remote == local:
            return None
        from harness import notices
        return notices.raise_notice(
            data_dir, "urgent_update", f"Urgent update: v{remote}", reason,
            key=f"urgent:{remote}")
    except Exception:
        log.warning("update_check: urgent_notice swallowed", exc_info=True)
        return None


def _background_check() -> None:
    """Run in a daemon thread — update cached remote version and, when the
    fetched manifest is urgent, raise the one notice that may pop up.

    Always clears the ``_in_flight`` single-flight guard, even on failure, so a
    transient network error can never wedge the checker shut for the process
    lifetime.
    """
    global _remote_version, _last_check_ts, _in_flight
    manifest = None
    rv = None
    try:
        manifest = _fetch_manifest()
        rv = ((manifest or {}).get("version") or "").strip() or None
    except Exception:
        log.debug("update_check: background fetch failed", exc_info=True)
    finally:
        with _lock:
            _remote_version = rv
            _last_check_ts = time.monotonic()
            _in_flight = False
    try:
        urgent_notice(_default_data_dir(), manifest)
    except Exception:
        log.debug("update_check: urgent notice failed", exc_info=True)
    log.debug("update_check: remote=%s", rv)


def check(data_dir: Optional[Path] = None) -> Optional[str]:
    """Return the remote version if it's newer than the local one, else None.

    Triggers a background fetch if the cache is stale. Returns immediately
    from cache — never blocks, never joins the fetch thread.
    """
    global _in_flight
    now = time.monotonic()
    with _lock:
        stale = _last_check_ts is None or (now - _last_check_ts) > _CHECK_INTERVAL
        spawn = stale and not _in_flight
        if spawn:
            _in_flight = True          # claim the single-flight slot *before* start
    if spawn:
        try:
            threading.Thread(target=_background_check, daemon=True).start()
        except Exception:
            log.debug("update_check: could not start fetch thread", exc_info=True)
            with _lock:
                _in_flight = False

    with _lock:
        remote = _remote_version

    if not remote:
        return None

    local = _read_local_version(data_dir)
    if not local:
        return None   # dev/source install — no .version file, no notification

    if remote != local:
        return remote
    return None


def should_notify(data_dir: Optional[Path] = None) -> Optional[str]:
    """Like check(), but only returns once per remote version.

    After we've notified the user about vX.Y.Z, suppress until the remote
    version changes again — no nagging on every single turn.
    """
    global _notified_version
    remote = check(data_dir)
    if not remote:
        return None
    with _lock:
        already = _notified_version == remote
    if already:
        return None
    with _lock:
        _notified_version = remote
    return remote
