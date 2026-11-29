"""THE RING REMEMBERS — the boot-time identity guard (docs/SPEC_ring_identity.md).

This is *observability*, never repair. The ring a body boots on is chosen by a
chain of derived paths; nothing has ever recorded WHICH store was opened. This
check makes a silent store change into a recorded, explained one:

 * read the boot-ritual record at ``<data root>/memory/boot-ritual.jsonl``
   (beside the mind, never inside the ring or the ``.env``);
 * compute this boot's fingerprint via :func:`ring_identity.identity`;
 * append one JSON line naming the parts — ``store``, ``active``, ``slots`` —
   so a mismatch can be *explained* rather than merely detected;
 * on a CHANGED identity, log a WARNING naming both fingerprints and the
   changed parts, and raise a ``malfunction`` notice keyed on the new
   fingerprint so repeated boots do not stack duplicates.

It NEVER restores, repairs, or re-points anything. It also NEVER raises: this
runs on the boot path, and a guard that can fail the boot is a second wound. A
junk ring, a corrupt record, or an unwritable path degrades to logging only.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from harness import notices
from harness.ring_identity import attached_slots, identity

log = logging.getLogger("aedelgard.boot_ring_guard")

RECORD_DIR = "memory"
RECORD_NAME = "boot-ritual.jsonl"


def _record_path(data_root) -> Path:
    return Path(data_root) / RECORD_DIR / RECORD_NAME


def _active_of(ring) -> str:
    if isinstance(ring, dict):
        return ring.get("_active") or ""
    return ""


def _attached_models(ring) -> dict[str, str]:
    """Return mapping of attached slot -> model (empty string if not set).

    A slot is "attached" when its entry is a dict with a truthy 'key'.
    """
    out: dict[str, str] = {}
    if not isinstance(ring, dict):
        return out
    for name, rec in ring.items():
        if name == "_active":
            continue
        try:
            if isinstance(rec, dict) and rec.get("key"):
                slot = name if isinstance(name, str) else str(name)
                out[slot] = rec.get("model") or ""
        except Exception:
            continue
    return out


def _last_record(path: Path):
    """The last valid record line (a dict with an ``fp`` key), or ``None``.

    A missing or unreadable file yields ``None``; each unparseable line is
    skipped. Never raises.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return None
    last = None
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        if isinstance(rec, dict) and "fp" in rec:
            last = rec
    return last


def _append(path: Path, record: dict) -> None:
    """Append one JSON line, creating the record directory if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def _changed_parts(prev: dict, store, active, slots: list,
                   models: dict | None = None, dotenv: str | None = None) -> list:
    """Name which of store/active/slots/models/dotenv differ from the previous record."""
    changed = []
    try:
        if prev.get("store") != store:
            changed.append(f"store {prev.get('store')!r} -> {store!r}")
        if prev.get("active") != active:
            changed.append(f"active {prev.get('active')!r} -> {active!r}")
        before_slots = list(prev.get("slots") or [])
        if before_slots != list(slots):
            changed.append(f"slots {before_slots!r} -> {list(slots)!r}")
        if models is not None:
            before_models = prev.get("models") or {}
            if before_models != models:
                changed.append(f"models {before_models!r} -> {models!r}")
        if dotenv is not None:
            before_dotenv = prev.get("dotenv")
            if before_dotenv != dotenv:
                changed.append(f"dotenv {before_dotenv!r} -> {dotenv!r}")
    except Exception:
        pass
    return changed


def _report_change(data_root, before, after, changed: list) -> None:
    """WARNING + one ``malfunction`` notice. Degrades to logging on failure."""
    detail = "; ".join(changed) if changed else "parts unrecorded"
    try:
        log.warning(
            "ring identity changed: %s -> %s (%s); no repair attempted",
            before, after, detail)
    except Exception:
        pass
    title = "The keyring this body boots on has changed"
    text = (
        f"The ring this body booted on is not the one recorded last time. "
        f"Fingerprint {before} -> {after}. Changed parts: {detail}. "
        f"No repair was attempted; the ring was recorded, not restored.")
    try:
        notices.raise_notice(data_root, "malfunction", title, text,
                             key=f"ring-identity:{after}")
    except Exception:
        log.warning("ring identity: could not raise notice", exc_info=True)


def check(data_root, ring, store, dotenv_path) -> dict:
    """Record this boot's ring identity and report whether it changed.

    Returns ``{"status": "first"|"same"|"changed", "fp", "before", "after"}``.
    Reads and records only — never repairs, never re-points — and never raises.
    """
    fp = ""
    before = None
    status = "first"
    try:
        fp = identity(ring, store, dotenv_path)
        slots = attached_slots(ring)
        models = _attached_models(ring)
        active = _active_of(ring)
        path = _record_path(data_root)
        prev = _last_record(path)
        if isinstance(prev, dict):
            before = prev.get("fp")
            status = "same" if before == fp else "changed"
        # Nothing attached → no keyring identity to remember; recording an
        # empty ring would be noise (and would create the record directory
        # where none belongs yet).
        if slots:
            record = {
                "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "fp": fp,
                "store": str(store),
                "active": active,
                "slots": slots,
                "models": models,
                "dotenv": str(dotenv_path),
            }
            try:
                _append(path, record)
            except Exception:
                log.warning("ring identity: could not write record", exc_info=True)
        if status == "changed":
            _report_change(data_root, before, fp,
                           _changed_parts(prev, str(store), active, slots, models, str(dotenv_path)))
    except Exception:
        log.warning("ring identity guard failed", exc_info=True)
    return {"status": status, "fp": fp, "before": before, "after": fp}


def record_known(data_root, ring, store, dotenv_path) -> dict:
    """Acknowledge an intentional model switch by recording the new identity.

    Returns ``{"status": "recorded"|"empty", "fp"}``.
    Never raises notices/warnings, never raises exceptions.
    """
    fp = ""
    try:
        slots = attached_slots(ring)
        if not slots:
            return {"status": "empty", "fp": ""}
        fp = identity(ring, store, dotenv_path)
        models = _attached_models(ring)
        active = _active_of(ring)
        path = _record_path(data_root)
        record = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "fp": fp,
            "store": str(store),
            "active": active,
            "slots": slots,
            "models": models,
            "dotenv": str(dotenv_path),
            "status": "recorded",
        }
        try:
            _append(path, record)
        except Exception:
            # Degrade silently — never raise from an intentional record.
            pass
    except Exception:
        # Never raise.
        pass
    return {"status": "recorded", "fp": fp}