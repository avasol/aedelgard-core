"""Skill usage telemetry sidecar (``skills/.usage.json``) and inactivity curator.

Adapted from NousResearch/hermes-agent ``tools/skill_usage.py`` and ``agent/curator.py``
(MIT License, 8719a66e). Keeps usage counters (``view_count``, ``use_count``, ``patch_count``,
``last_activity_at``, ``state``, ``pinned``) in a sidecar JSON file so ``skills/*.md``
files remain byte-clean and prompt caches are never invalidated by counter bumps.

Lifecycle:
  - ``active`` -> ``stale`` after ``stale_days`` (default 14) of inactivity
  - ``stale`` -> ``archived`` after ``archive_days`` (default 30) of inactivity,
    moving ``<slug>.md`` into ``skills/_archived/<slug>.md`` (non-destructive,
    matching ``skills/_dismissed/`` in ``harness/graft.py``).
  - Viewing, using, or patching a skill restores its state to ``active``.
  - ``pinned: true`` or operational/scar/blessed playbooks (``is_exempt_operational_skill``)
    are exempt from automatic inactivity transitions; after ``archive_days`` of
    inactivity they remain ``active`` in ``skills/`` and are surfaced in
    ``exempt_dormant`` for advisory review only.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger("aedelgard.skill_usage")

try:
    import fcntl as _fcntl
except ImportError:
    _fcntl = None

_THREAD_LOCK = threading.Lock()
_USAGE_FILENAME = ".usage.json"
_LOCK_FILENAME = ".usage.lock"
_ARCHIVED_DIRNAME = "_archived"

_EXEMPT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "scar_graft",
        re.compile(
            r"GRAFT provenance|scar\s+S\d{3}|Companion gate:\s*config/SCARS\.md",
            re.IGNORECASE,
        ),
    ),
    (
        "procedure",
        re.compile(
            r"^\s*(?:-\s*)?(?:origin\s*:\s*procedure|cadence\s*:\s*rare|exempt\s*:\s*true|pinned\s*:\s*true)\b",
            re.IGNORECASE | re.MULTILINE,
        ),
    ),
    (
        "blessed_operational",
        re.compile(
            r"(?<![A-Za-z])(?:blessed|sealed|established|procedure\s+amendment)(?![A-Za-z])[^\n]{0,40}20\d{2}-\d{2}-\d{2}|\bstanding\s+(?:orders|wish)\b",
            re.IGNORECASE,
        ),
    ),
)


def _now_iso(now: datetime | None = None) -> str:
    dt = now if now is not None else datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat(timespec="seconds")


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts or not isinstance(ts, str):
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def is_tracked_skill_file(path: str | Path) -> bool:
    """Return True if ``path`` is a trackable ``skills/<slug>.md`` file.

    Skills living under an ``extensions/`` tree belong to installed extensions:
    their approved hashes pin the file contents, so usage telemetry must never
    track (or write sidecars next to) them.
    """
    p = Path(path)
    if "extensions" in p.parent.parts:
        return False
    if p.suffix.lower() != ".md":
        return False
    if p.parent.name != "skills":
        return False
    if p.name.lower() == "readme.md":
        return False
    if p.stem.startswith("DRAFT_") or p.stem.startswith("_"):
        return False
    return True


def is_exempt_operational_skill(
    md_path: str | Path, entry: Mapping[str, Any] | dict[str, Any] | None = None
) -> tuple[bool, str | None]:
    """Return ``(is_exempt, reason)`` for rare operational / blessed / scar-grafted skills."""
    if isinstance(entry, dict):
        if entry.get("pinned"):
            return True, "pinned"
        if entry.get("exempt"):
            return True, str(entry.get("exempt_reason") or "exempt")
    p = Path(md_path)
    if not p.is_file():
        return False, None
    try:
        head = p.read_text(encoding="utf-8", errors="replace")[:2500]
    except OSError:
        return False, None
    for reason, rx in _EXEMPT_PATTERNS:
        if rx.search(head):
            return True, reason
    return False, None


@contextmanager
def _usage_lock(skills_dir: Path):
    skills_dir.mkdir(parents=True, exist_ok=True)
    lock_path = skills_dir / _LOCK_FILENAME
    with _THREAD_LOCK:
        if _fcntl is None:
            yield
            return
        fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        try:
            _fcntl.flock(fd, _fcntl.LOCK_EX)
            yield
        finally:
            with suppress(OSError):
                _fcntl.flock(fd, _fcntl.LOCK_UN)
            with suppress(OSError):
                os.close(fd)


def _usage_path(skills_dir: str | Path) -> Path:
    return Path(skills_dir) / _USAGE_FILENAME


def load_usage(skills_dir: str | Path) -> dict[str, dict[str, Any]]:
    """Read ``<skills_dir>/.usage.json``; returns ``{}`` if absent or corrupt."""
    p = _usage_path(skills_dir)
    if not p.exists():
        return {}
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _save_usage_unlocked(skills_dir: Path, data: dict[str, dict[str, Any]]) -> None:
    target = _usage_path(skills_dir)
    tmp = skills_dir / f".usage.json.tmp.{os.getpid()}"
    payload = json.dumps(data, indent=2, sort_keys=True) + "\n"
    tmp.write_text(payload, encoding="utf-8")
    os.replace(tmp, target)


def _default_entry(ts: str) -> dict[str, Any]:
    return {
        "view_count": 0,
        "use_count": 0,
        "patch_count": 0,
        "first_seen_at": ts,
        "last_viewed_at": None,
        "last_used_at": None,
        "last_activity_at": ts,
        "state": "active",
        "pinned": False,
    }


def _bump(
    skills_dir: str | Path,
    slug: str,
    field: str,
    ts_field: str | None = None,
    now: datetime | None = None,
) -> None:
    sdir = Path(skills_dir)
    if "extensions" in sdir.parts:
        # Extension skills are hash-pinned; never create .usage.json/.usage.lock there.
        return
    try:
        ts = _now_iso(now)
        with _usage_lock(sdir):
            data = load_usage(sdir)
            entry = dict(_default_entry(ts), **(data.get(slug) or {}))
            entry[field] = int(entry.get(field) or 0) + 1
            if ts_field:
                entry[ts_field] = ts
            entry["last_activity_at"] = ts
            if entry.get("state") in (None, "stale"):
                entry["state"] = "active"
            data[slug] = entry
            _save_usage_unlocked(sdir, data)
    except Exception as exc:
        log.debug("skill_usage bump failed for %s: %s", slug, exc)


def record_skill_view(
    skills_dir: str | Path, slug: str, *, now: datetime | None = None
) -> None:
    """Record a skill read/view in ``.usage.json`` without touching ``<slug>.md``."""
    _bump(skills_dir, slug, "view_count", "last_viewed_at", now=now)


def record_skill_use(
    skills_dir: str | Path, slug: str, *, now: datetime | None = None
) -> None:
    """Record a skill execution in ``.usage.json``."""
    _bump(skills_dir, slug, "use_count", "last_used_at", now=now)


def record_skill_patch(
    skills_dir: str | Path, slug: str, *, now: datetime | None = None
) -> None:
    """Record a skill creation/edit in ``.usage.json``."""
    _bump(skills_dir, slug, "patch_count", None, now=now)


def _curate_single_entry(
    sdir: Path,
    slug: str,
    entry: dict[str, Any],
    ref_now: datetime,
    ref_iso: str,
    stale_days: int,
    archive_days: int,
    staled: list[str],
    archived: list[str],
    exempt_dormant: list[str],
) -> None:
    if entry.get("state") == "archived" or entry.get("pinned"):
        return
    last_dt = _parse_iso(entry.get("last_activity_at") or entry.get("first_seen_at"))
    if last_dt is None:
        return
    age_days = (ref_now - last_dt).total_seconds() / 86400.0
    md_path = sdir / f"{slug}.md"
    exempt, reason = is_exempt_operational_skill(md_path, entry)
    if exempt:
        entry["exempt_reason"] = reason
        if age_days >= archive_days:
            exempt_dormant.append(slug)
        return
    if age_days >= archive_days:
        if md_path.exists():
            arch_dir = sdir / _ARCHIVED_DIRNAME
            arch_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(md_path), str(arch_dir / md_path.name))
        entry["state"] = "archived"
        entry["archived_at"] = ref_iso
        archived.append(slug)
    elif age_days >= stale_days and entry.get("state") == "active":
        entry["state"] = "stale"
        entry["staled_at"] = ref_iso
        staled.append(slug)


def curate_inactive_skills(
    skills_dir: str | Path,
    *,
    stale_days: int = 14,
    archive_days: int = 30,
    now: datetime | None = None,
) -> dict[str, list[str]]:
    """Transition inactive unpinned/non-exempt skills:
      - ``>= stale_days`` inactive -> ``state = "stale"``
      - ``>= archive_days`` inactive -> ``state = "archived"`` and move ``<slug>.md``
        to ``<skills_dir>/_archived/<slug>.md``.
      - Operational, blessed, or scar-grafted skills are NEVER auto-archived; after
        ``archive_days`` they remain ``active`` in ``skills/`` and are listed in
        ``exempt_dormant`` for advisory inspection.
    Returns ``{"staled": [...], "archived": [...], "exempt_dormant": [...]}``."""
    sdir = Path(skills_dir)
    if not sdir.is_dir():
        return {"staled": [], "archived": [], "exempt_dormant": []}
    ref_now = now if now is not None else datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)
    ref_iso = _now_iso(ref_now)
    staled: list[str] = []
    archived: list[str] = []
    exempt_dormant: list[str] = []

    with _usage_lock(sdir):
        data = load_usage(sdir)
        for md in sorted(sdir.glob("*.md")):
            if is_tracked_skill_file(md) and md.stem not in data:
                data[md.stem] = _default_entry(ref_iso)

        for slug, entry in list(data.items()):
            if isinstance(entry, dict):
                _curate_single_entry(
                    sdir, slug, entry, ref_now, ref_iso,
                    stale_days, archive_days, staled, archived, exempt_dormant,
                )

        _save_usage_unlocked(sdir, data)

    return {"staled": staled, "archived": archived, "exempt_dormant": exempt_dormant}
