"""THE UPSTREAM WATCH: tell the maintainer when upstream mempalace moves on.

Aedelgard rides upstream MemPalace (Milla Jovovich, Ben Sigman and the
MemPalace contributors) and adds its own layer on top. This module asks PyPI
which mempalace is current, compares it with the one this body runs, and, when
they differ, gives the maintainer a notice in Tower with the choices:
read the release notes, run the upgrade test on a copy of the palace, upgrade
(only once this body supports that release), snooze, or ignore that version.

It is for the maintainer of the build, not for everyone who runs a body. It is
OFF unless this machine opts in, with ``{"enabled": true}`` in
``<data root>/upstream_watch.json`` or ``AEDELGARD_UPSTREAM_WATCH=1``. The file
sits in the data root, not in config/, so it never rides a mind archive to
another body. Nothing here reaches the model: no tool, no prompt text.

It never upgrades anything. Every check and every choice is appended to
``<data root>/upstream_watch.log.jsonl``. Offline is normal: a failed check
keeps the last known answer and says it is stale.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.request
from pathlib import Path

log = logging.getLogger("aedelgard.upstream_watch")

PACKAGE = "mempalace"
PYPI_URL = f"https://pypi.org/pypi/{PACKAGE}/json"
STATE_FILE = "upstream_watch.json"
LOG_FILE = "upstream_watch.log.jsonl"
CHECK_EVERY = 6 * 3600       # seconds between checks
SNOOZE_FOR = 7 * 24 * 3600   # "snooze" hides the notice for a week
# An upgrade this body can take is a patch release of the library it runs
# (same major.minor). A new minor changes the palace format: that takes a body
# release with its own upgrade (harness/palace_upgrade.py), never a click here.
UPGRADE_TEST = "python scripts/mempalace_upgrade_test.py --version {latest} --palace <data root>/palace"


def _version(text) -> tuple[int, ...] | None:
    """'3.12.0' -> (3, 12, 0); None when it is not a plain release number."""
    try:
        return tuple(int(p) for p in str(text).split("."))
    except (TypeError, ValueError):
        return None


def installed_version() -> str:
    import mempalace
    return mempalace.__version__


def _read(data_root) -> dict:
    try:
        d = json.loads((Path(data_root) / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _write(data_root, state: dict) -> None:
    path = Path(data_root) / STATE_FILE
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _log(data_root, event: str, **fields) -> None:
    line = json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "event": event, **fields})
    try:
        with open(Path(data_root) / LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError as e:
        log.warning("upstream watch log not written: %s", e)


def enabled(data_root) -> bool:
    if os.environ.get("AEDELGARD_UPSTREAM_WATCH", "").strip().lower() in ("1", "true", "yes"):
        return True
    return _read(data_root).get("enabled") is True


def fetch_pypi(timeout: float = 10.0) -> dict:
    """Latest release on PyPI: version, upload time, release-notes link."""
    req = urllib.request.Request(PYPI_URL, headers={"User-Agent": "aedelgard-upstream-watch"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    info = data.get("info") or {}
    latest = str(info.get("version") or "")
    if _version(latest) is None:
        raise ValueError(f"PyPI gave no usable version: {latest!r}")
    urls = info.get("project_urls") or {}
    notes = next((v for k, v in urls.items()
                  if k.lower() in ("changelog", "release notes", "releases", "changes")), None)
    files = (data.get("releases") or {}).get(latest) or []
    return {"latest": latest,
            "released": (files[0].get("upload_time_iso_8601") if files else None),
            "notes_url": notes or f"https://pypi.org/project/{PACKAGE}/{latest}/"}


def check(data_root, *, force: bool = False, fetch=None, now: float | None = None) -> dict:
    """Ask PyPI unless the last answer is fresh. Returns the stored state."""
    now = time.time() if now is None else now
    state = _read(data_root)
    last = state.get("checked_at")
    if not force and last is not None and now - float(last) < CHECK_EVERY:
        return state
    try:
        found = (fetch or fetch_pypi)()
    except Exception as e:  # offline, PyPI down, a proxy: keep the last answer
        state.update(checked_at=now, offline=True, error=f"{type(e).__name__}: {e}"[:200])
        _write(data_root, state)
        _log(data_root, "check_failed", error=state["error"], last_known=state.get("latest"))
        return state
    state.update(found, checked_at=now, offline=False, error=None)
    state.setdefault("first_seen", {}).setdefault(found["latest"], now)
    _write(data_root, state)
    _log(data_root, "checked", latest=found["latest"], installed=installed_version())
    return state


def status(data_root, *, now: float | None = None, ours: str | None = None) -> dict:
    """What Tower shows. ``show`` is False unless the versions differ and the
    maintainer has not snoozed or ignored this one."""
    if not enabled(data_root):
        return {"enabled": False, "show": False}
    now = time.time() if now is None else now
    state = _read(data_root)
    ours = ours or installed_version()
    latest = state.get("latest")
    t, o = _version(latest), _version(ours)
    divergent = bool(t and o and t != o)
    snoozed = float(state.get("snoozed_until") or 0) > now and state.get("snoozed_version") == latest
    ignored = latest in (state.get("ignored") or [])
    supported = bool(t and o) and t[:2] == o[:2] and t > o
    return {
        "enabled": True, "installed": ours, "latest": latest,
        "released": state.get("released"), "checked_at": state.get("checked_at"),
        "offline": bool(state.get("offline")), "error": state.get("error"),
        "divergent": divergent, "newer": bool(divergent and t > o),
        "snoozed": snoozed, "ignored": ignored,
        "show": divergent and not snoozed and not ignored,
        "options": {
            "release_notes": state.get("notes_url"),
            "upgrade_test": UPGRADE_TEST.format(latest=latest) if latest else None,
            "upgrade": {"supported": supported,
                        "why": None if supported else
                        f"Not yet supported by this body (built on mempalace {ours}). "
                        "It will not upgrade on its own."},
            "snooze_days": SNOOZE_FOR // 86400,
        },
    }


def decide(data_root, action: str, version: str, *, now: float | None = None) -> dict:
    """Record the maintainer's choice for *version*: snooze, ignore or unignore."""
    if action not in ("snooze", "ignore", "unignore", "notes", "upgrade_test"):
        raise ValueError(f"unknown action {action!r}")
    now = time.time() if now is None else now
    state = _read(data_root)
    ignored = [v for v in state.get("ignored") or [] if v != version]
    if action == "snooze":
        state.update(snoozed_until=now + SNOOZE_FOR, snoozed_version=version)
    elif action == "ignore":
        ignored.append(version)
    if action in ("ignore", "unignore"):
        state["ignored"] = ignored
    _write(data_root, state)
    _log(data_root, "decision", action=action, version=version)
    return state


_started = False


def start(data_root_fn, *, first_delay: float = 30.0) -> None:
    """Check at startup and every CHECK_EVERY seconds, in a daemon thread.
    A machine that has not opted in costs one file read per round."""
    global _started
    if _started:
        return
    _started = True

    def _run():
        time.sleep(first_delay)
        while True:
            try:
                root = data_root_fn()
                if enabled(root):
                    check(root)
            except Exception as e:
                log.warning("upstream watch round failed: %s", e)
            time.sleep(CHECK_EVERY)

    threading.Thread(target=_run, name="upstream-watch", daemon=True).start()
