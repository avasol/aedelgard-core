"""Disk Reaper — prunes rebuildable scaffolding under the data root.

Reaps ONLY:
1. Orphan project venvs: venvs/<16-hex>/ whose aedelgard-venv.json names a
   project path that no longer exists.
2. Old ended drone job copies: drone/jobs/<12-hex>/work/ for jobs with no
   running marker and brief.json older than 14 days (configurable).

Everything else is KEPT. Every reap logged to logs/reaper.jsonl; one REAPER
line lands in the daily log when something was reaped or disk >= 85% used.
"""

import asyncio
import json
import logging
import os
import re
import shutil
import time
from pathlib import Path

log = logging.getLogger(__name__)

WARN_PCT = 85
JOB_AGE_DAYS = 14

_VENV_DIGEST_RE = re.compile(r"^[0-9a-f]{16}$")
_JOB_ID_RE = re.compile(r"^[0-9a-f]{12}$")


def _dir_bytes(path: Path) -> int:
    """Total size of files under path via os.walk without following symlinks."""
    total = 0
    try:
        for root, _dirs, files in os.walk(path, followlinks=False):
            for f in files:
                fp = Path(root) / f
                try:
                    st = fp.lstat()
                    total += st.st_size
                except OSError:
                    pass
    except OSError:
        pass
    return total


def plan(data_root: Path, now: float | None = None, job_age_days: int = JOB_AGE_DAYS) -> list[dict]:
    """Return list of dicts {kind, path, bytes, reason} for things to reap. Deletes nothing."""
    if now is None:
        now = time.time()
    data_root = Path(data_root)
    items = []

    # Rule 1: orphan venvs
    venvs_dir = data_root / "venvs"
    if venvs_dir.is_dir():
        for child in venvs_dir.iterdir():
            if child.is_symlink() or os.path.isjunction(child):
                continue
            if not _VENV_DIGEST_RE.match(child.name):
                continue
            marker = child / "aedelgard-venv.json"
            if not marker.is_file():
                continue
            try:
                data = json.loads(marker.read_text(encoding="utf-8"))
                project = data.get("project")
                if not isinstance(project, str) or not project.strip():
                    continue
                project_path = Path(project)
                if project_path.exists():
                    continue
                # orphan confirmed
                b = _dir_bytes(child)
                items.append({
                    "kind": "venv",
                    "path": str(child),
                    "bytes": b,
                    "reason": f"project {project_path} no longer exists",
                })
            except (OSError, json.JSONDecodeError, TypeError, KeyError):
                continue

    # Rule 2: old ended drone job work dirs
    jobs_dir = data_root / "drone" / "jobs"
    running_dir = data_root / "drone" / "running"
    if jobs_dir.is_dir():
        for child in jobs_dir.iterdir():
            if child.is_symlink() or os.path.isjunction(child):
                continue
            if not _JOB_ID_RE.match(child.name):
                continue
            work_dir = child / "work"
            if not work_dir.is_dir():
                continue
            running_marker = running_dir / f"{child.name}.json"
            if running_marker.exists():
                continue
            # age check
            brief = child / "brief.json"
            if brief.is_file():
                mtime = brief.stat().st_mtime
            else:
                mtime = child.stat().st_mtime
            if mtime > now - job_age_days * 86400:
                continue
            # old ended job confirmed
            b = _dir_bytes(work_dir)
            items.append({
                "kind": "drone_work",
                "path": str(work_dir),
                "bytes": b,
                "reason": f"job {child.name} ended and brief.json older than {job_age_days} days",
            })

    return items


def run(
    data_root: Path,
    now: float | None = None,
    disk_usage=None,
    job_age_days: int = JOB_AGE_DAYS,
) -> dict:
    """Reap planned items, log each, write daily log line if reaped or disk >= WARN_PCT.

    Returns {reaped: [], freed_bytes: int, used_pct: int, warn: bool}.
    Never raises.
    """
    if disk_usage is None:
        disk_usage = shutil.disk_usage

    data_root = Path(data_root)
    if not data_root.exists():
        return {"reaped": [], "freed_bytes": 0, "used_pct": 0, "warn": False}

    try:
        planned = plan(data_root, now=now, job_age_days=job_age_days)
    except Exception:
        planned = []

    reaped = []
    freed_bytes = 0

    # Prepare reaper log
    log_path = data_root / "logs" / "reaper.jsonl"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

    for item in planned:
        p = Path(item["path"])
        try:
            if p.exists():
                shutil.rmtree(p)
            reaped.append(item)
            freed_bytes += item["bytes"]
            # log each reaped item
            try:
                with open(log_path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({
                        "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(now or time.time())),
                        "kind": item["kind"],
                        "path": item["path"],
                        "bytes": item["bytes"],
                        "reason": item["reason"],
                    }) + "\n")
            except OSError:
                pass
        except Exception:
            continue

    # disk usage
    try:
        du = disk_usage(str(data_root))
        used_pct = round(du.used * 100 / du.total) if du.total else 0
    except Exception:
        used_pct = 0
    warn = used_pct >= WARN_PCT

    # daily log line if reaped or warn
    if reaped or warn:
        try:
            if now is None:
                now = time.time()
            day = time.strftime("%Y-%m-%d", time.localtime(now))
            hm = time.strftime("%H:%M", time.localtime(now))
            mem_path = data_root / "memory" / f"{day}.md"
            mem_path.parent.mkdir(parents=True, exist_ok=True)
            gb = freed_bytes / (1024 ** 3)
            line = f"- **{hm}:** REAPER: freed {gb:.1f} GB across {len(reaped)} items; disk {used_pct}% used\n"
            with open(mem_path, "a", encoding="utf-8") as fh:
                fh.write(line)
        except Exception:
            pass

    log.info("reaper: reaped %d items, freed %.1f MB, disk %d%% used, warn=%s",
             len(reaped), freed_bytes / (1024 ** 2), used_pct, warn)

    return {
        "reaped": reaped,
        "freed_bytes": freed_bytes,
        "used_pct": used_pct,
        "warn": warn,
    }


def schedule(memory_dir: str):
    """Schedule a reaper run on the running event loop. Returns None if no loop."""
    try:
        data_root = Path(memory_dir).parent
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    except Exception:
        return None
    try:
        return loop.run_in_executor(None, run, data_root)
    except Exception:
        return None