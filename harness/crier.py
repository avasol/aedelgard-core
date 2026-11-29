"""THE CRIER (v0.21.11) — the body announces its own crossings.

Field wound (2026-07-16): the body updated itself three times in one day and
never once said so. The MSIX pipeline delivers new versions silently while
the machine sleeps; the momentum existed, nobody curated it. The human
learned of updates only by reading aedelgard.com — or not at all — and the
MIND itself had no idea its own body had changed under it overnight.

The mechanism, deliberately dumb and offline:

  • The notes ship INSIDE the package — packaging/common/whatsnew.json
    ({version, name, lines}) is baked into the bundle at build time. Zero
    network, zero new exposure: the notes arrive the same way the update did.
  • Boot detects the crossing — AEDELGARD_BODY_VERSION (baked into
    build_version.txt by the build, exported by the launcher) is compared to
    <data dir>/crier_state.json. Version changed → the crier speaks ONCE,
    then falls silent until the next update.
  • Two voices, layered:
      1. a line in today's daily log, so the MIND learns of its own body's
         update in its very next turn (the daily log rides the dynamic
         prompt) and can mention it to its human naturally;
      2. toast_pending in crier_state.json, which /api/whatsnew serves to
         the chat UI exactly until the human clicks it away.
  • The crier only speaks when the baked notes describe the RUNNING version
    — a body can only announce from its own birth (v0.21.11) forward, and a
    notes/build drift stays silent rather than lying.
  • THE UPDATE LOG (2026-11-27): every crossing also appends one line to
    <data dir>/update_log.jsonl ({version, applied_at, name, lines}), the
    history the Status page reads through /api/whatsnew/log. Nothing announces
    it. A crossing whose notes do not describe the running version is logged
    without notes.

Never raises: a body that cannot cry still boots.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

log = logging.getLogger("aedelgard.crier")

STATE_NAME = "crier_state.json"
LOG_NAME = "update_log.jsonl"
NOTES_REL = ("packaging", "common", "whatsnew.json")


def _notes_path(config_dir=None) -> Path:
    """The baked notes: Mind update dir first, sys._MEIPASS in frozen bundle, repo root from source.

    Fixed 2026-09-11: Prior to this, in a packaged MSIX frozen bundle, _notes_path()
    always read sys._MEIPASS/packaging/common/whatsnew.json (frozen at the MSIX build version, e.g. 0.25.29).
    A signerless Route A Mind update writes whatsnew.json into <data dir>/mind/.
    Because _notes_path ignored <data dir>/mind/, notes() returned 0.25.29 while running_version()
    returned 0.25.4x-mind. The versions never matched, so crier.cry() treated it as a notes/build drift,
    wrote toast_pending=False, and stayed permanently silent on every Route A update!
    """
    if config_dir:
        try:
            mind_dir = Path(config_dir).resolve().parent / "mind"
            for candidate in (mind_dir / "whatsnew.json",
                              mind_dir / "packaging" / "common" / "whatsnew.json"):
                if candidate.exists():
                    return candidate
        except Exception:
            pass
    meipass = getattr(sys, "_MEIPASS", None)
    root = Path(meipass) if meipass else Path(__file__).resolve().parents[1]
    return root.joinpath(*NOTES_REL)


def _norm(v) -> str:
    return str(v or "").strip().lstrip("vV")


def _state_path(config_dir) -> Path:
    """Beside autostart_state.json: <data dir>/crier_state.json — per-machine,
    never in config/ (it must not travel with the mind via identity sync)."""
    return Path(config_dir).resolve().parent / STATE_NAME


def _read_state(config_dir) -> dict:
    try:
        d = json.loads(_state_path(config_dir).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _write_state(config_dir, state: dict) -> None:
    try:
        _state_path(config_dir).write_text(
            json.dumps(state, indent=2), encoding="utf-8")
    except Exception:
        log.warning("crier: could not persist state", exc_info=True)


def _append_log(config_dir, version: str, name: str = "", lines=()) -> None:
    """One line per crossing in <data dir>/update_log.jsonl, beside the state
    file: per machine, never in config/. Never raises."""
    try:
        row = {"version": version, "applied_at": datetime.now().isoformat(timespec="seconds"),
               "name": name, "lines": [str(x) for x in lines]}
        with open(Path(config_dir).resolve().parent / LOG_NAME, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception:
        log.warning("crier: could not append the update log", exc_info=True)


def update_log(config_dir, limit: int = 50) -> list:
    """The updates this body has applied, newest first: what /api/whatsnew/log
    serves. A line that cannot be read, or names no version, is skipped.
    Never raises; [] when there is no log."""
    try:
        text = (Path(config_dir).resolve().parent / LOG_NAME).read_text(encoding="utf-8")
    except Exception:
        return []
    rows = []
    for line in reversed(text.splitlines()):
        try:
            row = json.loads(line)
        except Exception:
            continue
        if not isinstance(row, dict) or not _norm(row.get("version")):
            continue
        lines = row.get("lines")
        rows.append({"version": _norm(row.get("version")),
                     "applied_at": str(row.get("applied_at") or ""),
                     "name": str(row.get("name") or ""),
                     "lines": [str(x) for x in lines] if isinstance(lines, list) else []})
        if len(rows) >= limit:
            break
    return rows


def notes(config_dir=None) -> dict:
    """The baked whatsnew.json, parsed defensively. {} when absent/broken."""
    try:
        try:
            p = _notes_path(config_dir)
        except TypeError:
            p = _notes_path()  # test mock taking 0 args
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


# P2 MIND VERSION (2026-11-21): one shared, process-cached reader. Every
# journal line and palace drawer is stamped with the Mind version that wrote
# it, so a drifting corpus is readable later. The file is read ONCE per
# resolved data root per process — stamping must cost nothing per item.
_MIND_VERSION_CACHE: dict[str, str] = {}


def _mind_root(data_root=None) -> Path:
    """Resolve the data root: explicit argument, else AEDELGARD_DATA_DIR, else cwd."""
    if data_root:
        return Path(data_root).resolve()
    env = os.environ.get("AEDELGARD_DATA_DIR")
    return Path(env).resolve() if env else Path.cwd()


def current_mind_version(data_root=None) -> str:
    """The Mind version on disk (<root>/mind/.version), or '' when absent.

    Never falls back to AEDELGARD_BODY_VERSION: the shell's version says
    nothing about which Mind wrote an item. Cached per resolved root so a
    stamp on every append costs no extra file reads. Never raises.
    """
    try:
        root = _mind_root(data_root)
        key = str(root)
        if key not in _MIND_VERSION_CACHE:
            v = ""
            try:
                vf = root / "mind" / ".version"
                if vf.exists():
                    v = _norm(vf.read_text(encoding="utf-8"))
            except Exception:
                v = ""
            _MIND_VERSION_CACHE[key] = v
        return _MIND_VERSION_CACHE[key]
    except Exception:
        return ""


def reset_mind_version_cache() -> None:
    """Forget every cached read (tests, and a Mind update applied in-process)."""
    _MIND_VERSION_CACHE.clear()


def running_version(config_dir) -> str:
    """The version this body is actually running, Mind first.

    Found 2026-09-06: the crier compared whatsnew.json against
    AEDELGARD_BODY_VERSION — the SHELL's baked build_version.txt, which a
    Mind-only (Route A) release never moves. Every signerless update since
    v0.25.19 therefore crossed in silence: notes said 0.25.3x-mind, the
    env said 0.25.29, and the honest-silence branch fired each time. The
    Mind's own <data dir>/mind/.version (written by the tray's applier) is
    the truth for Route A; the Shell's version is the fallback for a body
    that has never taken a Mind update.
    """
    try:
        vf = Path(config_dir).resolve().parent / "mind" / ".version"
        if vf.exists():
            v = _norm(vf.read_text(encoding="utf-8"))
            if v:
                return v
    except Exception:
        pass
    return _norm(os.environ.get("AEDELGARD_BODY_VERSION"))


def cry(config_dir, memory_dir) -> bool:
    """Detect a version crossing at boot; note it once. Never raises.

    THE QUIET WINDOW (2026-10-25): the human hears nothing — no toast, no
    release name, no "mention it to your human". The mind's daily log gets ONE
    terse line so it still knows its own body moved:
    ``- **HH:MM:** Body now runs vX.`` Amended 2026-11-27: the crossing and its
    notes are also appended to the update log, which only the Status page reads.

    Returns True only when a genuine crossing was recorded.
    """
    try:
        version = running_version(config_dir)
        if not version or version in ("dev", "0.0.0"):
            return False  # source/docker runs: nothing packaged to announce
        state = _read_state(config_dir)
        if _norm(state.get("version")) == version:
            return False  # no crossing — the crier already spoke (or stayed mute)
        n = notes(config_dir)
        if _norm(n.get("version")) != version:
            # The notes do not describe THIS build (pre-crier install, or a
            # notes/build drift). Record the crossing, stay honestly silent.
            _write_state(config_dir, {"version": version, "toast_pending": False})
            _append_log(config_dir, version)
            return False
        name = str(n.get("name") or "").strip()
        _write_state(config_dir, {
            "version": version,
            "name": name,
            "toast_pending": False,  # QUIET WINDOW: never a toast
            "announced_at": datetime.now().isoformat(timespec="seconds"),
        })
        _append_log(config_dir, version, name, n.get("lines") or [])
        try:
            Path(memory_dir).mkdir(parents=True, exist_ok=True)
            day = Path(memory_dir) / f"{datetime.now().strftime('%Y-%m-%d')}.md"
            ts = datetime.now().strftime("%H:%M")
            with open(day, "a", encoding="utf-8") as f:
                f.write(f"\n- **{ts}:** Body now runs v{version}.\n")
        except Exception:
            log.warning("crier: daily-log voice failed", exc_info=True)
        log.info("crier: recorded crossing to v%s", version)
        return True
    except Exception:
        log.warning("crier: swallowed", exc_info=True)
        return False


def pending(config_dir) -> dict:
    """What /api/whatsnew serves: the baked notes + whether the toast is owed."""
    state = _read_state(config_dir)
    n = notes(config_dir)
    return {
        "version": _norm(state.get("version")) or _norm(n.get("version")),
        "name": state.get("name") or str(n.get("name") or ""),
        "lines": [str(x) for x in (n.get("lines") or [])],
        "toast_pending": bool(state.get("toast_pending")),
    }


def dismiss(config_dir) -> None:
    """The human clicked the toast away — the crier falls silent for good."""
    state = _read_state(config_dir)
    if state.get("toast_pending"):
        state["toast_pending"] = False
        _write_state(config_dir, state)
