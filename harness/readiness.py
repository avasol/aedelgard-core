"""UI-1 · THE LIVE STATUS LINE — the body's own readiness check (pure).

``check`` answers one honest question: is memory, are the dreams (the
scheduler's rhythms), are the tools, and is the disk holding the data root
actually ready right now? It never raises: a check whose inputs explode
reports ``"check failed"`` and moves on, because the caller is a status line
that polls forever.
"""
from __future__ import annotations

import os
import shutil
import threading
from pathlib import Path

from . import palace_io as _palace_io

# Seconds to wait for the palace lock before asking WHO holds it (Part 2).
_PALACE_LOCK_PROBE_TIMEOUT = 2.0

# Past this, even a NAMED operation is no longer "busy work" — it is stalled.
# Below it, archiving/mining/indexing must never flash the Tower red.
_PALACE_LOCK_WEDGE_SECONDS = 120.0


# ONE threshold in the body, not two that can drift apart (I-030a).
try:
    from harness import reaper
    DISK_WARN_PCT = reaper.WARN_PCT
except Exception:
    DISK_WARN_PCT = 85

_NAMES = ("memory", "dreams", "tools", "disk")

# ── I-061: the readiness poll must not re-load HNSW on every tick ────────────
# `/api/readiness` polls every 20s. Reloading the HNSW segment metadata on an
# unchanged palace burned CPU for a verdict that could not have changed, and a
# probe landing on top of a mine read files mid-write. So: one small cache keyed
# by the palace's own file identity, and one NON-blocking lock that turns a
# concurrent probe (or an in-flight mine) into a skip instead of a stall.
_HNSW_PROBE_LOCK = threading.Lock()
_HNSW_PROBE_CACHE: dict = {}
_HNSW_PROBE_CACHE_MAX = 16
_HNSW_COLLECTION = "mempalace_drawers"
# Lock files a miner may hold at the palace root (POSIX flock, non-blocking peek).
_MINE_LOCK_FILES = (".mine.lock", "mine.lock", ".palace.lock", "palace.lock")


def _palace_signature(palace_dir) -> tuple | None:
    """Identity of the palace files that decide an HNSW verdict (I-061a).

    `chroma.sqlite3`'s size+mtime is the primary invalidation signal: every
    drawer write and every mine moves at least one of them. The HNSW segment
    metadata is folded in too, because a flush can rewrite the index (changing
    the counts) without necessarily moving the database. No database means
    nothing to key on, so the caller probes uncached.
    """
    try:
        root = Path(palace_dir)
        st = (root / "chroma.sqlite3").stat()
    except Exception:
        return None
    parts = [st.st_mtime_ns, st.st_size]
    try:
        for meta in root.glob("*/index_metadata.pickle"):
            m = meta.stat()
            parts.extend((m.st_mtime_ns, m.st_size))
    except Exception:
        pass
    return tuple(parts)


def _cached_verdict(key, sig) -> dict | None:
    """Return the cached verdict for `key` only if the palace still matches `sig`."""
    if sig is None:
        return None
    try:
        hit = _HNSW_PROBE_CACHE.get(key)
    except Exception:
        return None
    if hit and hit[0] == sig and isinstance(hit[1], dict):
        return hit[1]
    return None


def _remember_verdict(key, sig, verdict) -> None:
    """Cache a verdict against the palace signature it was measured on."""
    if sig is None or not isinstance(verdict, dict):
        return
    try:
        if len(_HNSW_PROBE_CACHE) >= _HNSW_PROBE_CACHE_MAX:
            _HNSW_PROBE_CACHE.clear()
        _HNSW_PROBE_CACHE[key] = (sig, verdict)
    except Exception:
        pass


def _last_verdict(key) -> dict | None:
    """The last verdict actually measured for `key`, whatever the palace holds now.

    Used only when a probe is skipped (a mine is rewriting the files, so no fresh
    evidence exists). Reporting the last honest reading keeps a known divergence
    red through the mine instead of flipping the light green on "unknown".
    """
    try:
        hit = _HNSW_PROBE_CACHE.get(key)
    except Exception:
        return None
    return hit[1] if hit and isinstance(hit[1], dict) else None


def _lock_is_held(lock) -> bool:
    """True when `lock` is currently held. Never blocks, never raises.

    Anything unexpected — no lock, a non-lock, a broken lock — reads as
    "not held": this is a best-effort skip signal, not a gate.
    """
    if lock is None:
        return False
    locked = getattr(lock, "locked", None)
    if callable(locked):
        try:
            return bool(locked())
        except Exception:
            return False
    acquire = getattr(lock, "acquire", None)
    if not callable(acquire):
        return False
    try:
        if not acquire(blocking=False):
            return True
        release = getattr(lock, "release", None)
        if callable(release):
            release()
        return False
    except Exception:
        return False


def _mine_lock_file_held(palace_dir) -> bool:
    """Non-blocking flock peek at the palace's mine lock file(s), if any.

    A miner (ours or an external CLI run) holds an exclusive flock for its whole
    run. Trying the same flock without waiting tells us whether one is in
    flight; a failed attempt means "busy", not "locked forever".
    """
    if os.name == "nt":
        return False
    import fcntl
    for name in _MINE_LOCK_FILES:
        fd = None
        try:
            fd = os.open(str(Path(palace_dir) / name), os.O_RDWR)
        except Exception:
            continue
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            fcntl.flock(fd, fcntl.LOCK_UN)
        except Exception:
            continue
        finally:
            if fd is not None:
                os.close(fd)
    return False


def _mine_in_flight(palace_dir) -> bool:
    """Is a palace mine holding the lock right now? (I-061b; never blocks)

    Two keys are checked: the process's own mine gate / `palace._MINE_LOCK`
    (locks, peeked with `.locked()`), and the on-disk mine lock file an external
    miner holds. A probe that races a mine reads half-written metadata and can
    only produce a lie, so it is skipped instead.
    """
    try:
        from . import palace_mine_guard
        # MemPalace 3.12's real `mine_palace_<hash>.lock`: the library's own
        # per-palace OS lock, which the legacy filenames below never match.
        try:
            if palace_mine_guard.probe_mine_lock(str(palace_dir)) is not None:
                return True
        except TypeError:
            # probe_mine_lock forwards lock_dir= to mine_lock_candidates, so
            # a 1-arg stand-in in tests needs candidate probing directly.
            if any(palace_mine_guard._probe_lock_file(lock) is not None
                   for lock in palace_mine_guard.mine_lock_candidates(str(palace_dir))):
                return True
        # Peek the process gate without creating it (``_gate()`` would build an
        # asyncio.Lock just to ask a question; an unbuilt gate is simply open).
        if _lock_is_held(getattr(palace_mine_guard, "_MINE_GATE", None)):
            return True
    except Exception:
        pass
    try:
        from . import palace
        if _lock_is_held(getattr(palace, "_MINE_LOCK", None)):
            return True
    except Exception:
        pass
    try:
        return _mine_lock_file_held(palace_dir)
    except Exception:
        return False


def _entry(name: str, ok: bool, detail: str) -> dict:
    return {"name": name, "ok": bool(ok), "detail": detail}


@_palace_io.locked
def _probe_palace_readable(palace_dir) -> int:
    """Prove the palace can be READ, not merely that it exists (I-022).

    Existence is not function: `/api/readiness` once reported "ready" while
    `palace_taxonomy` was dead with "too many SQL variables", because this
    check only looked at the directory. Return the drawer count on a real read,
    or raise so the caller turns the light red. Cheap by design — a `count()`
    opens the store and reads its row count; it never scans the collection.
    """
    import sqlite3
    from pathlib import Path
    db = Path(palace_dir) / "chroma.sqlite3"
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2.0)
    try:
        row = con.execute("SELECT COUNT(*) FROM embeddings").fetchone()
        return int(row[0]) if row else 0
    finally:
        con.close()


def _check_and_heal_orphans(palace_dir: str, verdict: dict) -> dict:
    """Verify no unreplayable SQLite->HNSW orphans hide beneath flush-lag tolerance."""
    from harness.palace_hnsw_guard import find_unindexed_hnsw_orphans, heal_unindexed_hnsw_orphans
    orphans = find_unindexed_hnsw_orphans(palace_dir, "mempalace_drawers")
    if not orphans:
        return verdict
    heal_unindexed_hnsw_orphans(palace_dir, "mempalace_drawers")
    remaining = find_unindexed_hnsw_orphans(palace_dir, "mempalace_drawers")
    if not remaining:
        return verdict
    sc = int(verdict.get("sqlite_count", 0) or 0)
    return {
        "status": "diverged",
        "diverged": True,
        "sqlite_count": sc,
        "hnsw_count": max(0, sc - len(remaining)),
        "divergence": len(remaining),
        "unindexed_orphans": len(remaining),
    }


@_palace_io.locked
def _run_hnsw_probe(palace_dir) -> dict | None:
    """The actual (expensive) HNSW read. Only ever called under the probe lock."""
    try:
        from mempalace.backends.chroma import hnsw_capacity_status
        verdict = hnsw_capacity_status(str(palace_dir), _HNSW_COLLECTION)
    except Exception:
        return None
    if isinstance(verdict, dict) and verdict.get("status") == "ok" and verdict.get("diverged") is False:
        try:
            return _check_and_heal_orphans(str(palace_dir), verdict)
        except Exception:
            return verdict
    return verdict


def _probe_hnsw_status(palace_dir) -> dict | None:
    """HNSW divergence verdict, cached by palace file identity (I-061).

    Three honest exits before any HNSW work happens:
      1. the palace files are unchanged since the last probe → reuse that
         verdict instead of re-unpickling the segment metadata every 20s;
      2. another probe already holds `_HNSW_PROBE_LOCK` → return at once (no
         waiting, no second concurrent HNSW load);
      3. a palace mine is in flight → return at once; probing files a miner is
         rewriting can only report a lie.
    A skip reuses the last measured verdict when there is one (so a known
    divergence stays red through the mine) and returns ``None`` — "no fresh
    evidence", never divergence — when this palace was never probed before.
    """
    key = (str(palace_dir), _HNSW_COLLECTION)
    sig = _palace_signature(palace_dir)
    cached = _cached_verdict(key, sig)
    if cached is not None:
        return cached
    if not _HNSW_PROBE_LOCK.acquire(blocking=False):
        return _last_verdict(key)
    try:
        # Re-check inside the lock: the probe we skipped past may have filled
        # the cache for exactly this signature.
        cached = _cached_verdict(key, sig)
        if cached is not None:
            return cached
        if _mine_in_flight(palace_dir):
            return _last_verdict(key)
        verdict = _run_hnsw_probe(palace_dir)
    finally:
        _HNSW_PROBE_LOCK.release()
    _remember_verdict(key, sig, verdict)
    return verdict


def _palace_busy_entry() -> dict:
    """The memory verdict when `LOCK` could not be taken: busy work or a wedge?

    A tracked holder (`palace_io.hold` / `@locked`) younger than
    `_PALACE_LOCK_WEDGE_SECONDS` is legitimate work, so memory stays OK and the
    status line says calmly what is happening. An older tracked holder, or an
    untracked raw `with palace_io.LOCK:` caller we cannot name, is a wedge.
    """
    try:
        holder = _palace_io.active_lock_holder()
    except Exception:
        holder = None
    if not isinstance(holder, dict):
        return _entry("memory", False, "palace lock wedged (busy)")
    try:
        elapsed = float(holder.get("elapsed", 0.0))
    except Exception:
        return _entry("memory", False, "palace lock wedged (busy)")
    op = holder.get("op") or "palace work"
    if elapsed < _PALACE_LOCK_WEDGE_SECONDS:
        return _entry("memory", True, f"palace busy ({op})")
    return _entry("memory", False, f"palace lock wedged ({op}, {int(elapsed)}s)")


def _memory(palace_path, palace_off: bool) -> dict:
    if palace_off:
        return _entry("memory", False, "off by choice")
    try:
        p = Path(palace_path)
        ok = p.is_dir() and os.access(str(p), os.R_OK)
    except Exception:
        return _entry("memory", False, "check failed")
    if not ok:
        return _entry("memory", False, "palace missing")
    # A fresh body has no database yet — nothing to read, not a failure.
    if not (p / "chroma.sqlite3").exists():
        return _entry("memory", True, "palace reachable")
    # NEVER block forever on a wedged palace lock: `/api/readiness` must degrade
    # loudly in seconds, not hang every health poll behind a dead write.
    try:
        if not _palace_io.LOCK.acquire(timeout=_PALACE_LOCK_PROBE_TIMEOUT):
            # Name the holder before judging it, and never probe HNSW here: that
            # probe needs `LOCK` and would block behind the very work we just saw.
            return _palace_busy_entry()
        try:
            n = _probe_palace_readable(p)
        finally:
            _palace_io.LOCK.release()
    except Exception:
        # The directory is there but the store cannot be read: the instrument
        # is blind. Say so — a green light over a blind instrument is the
        # very failure this check exists to catch.
        return _entry("memory", False, "palace unreadable")
    verdict = _probe_hnsw_status(p)
    if isinstance(verdict, dict) and verdict.get("status") == "diverged" and verdict.get("diverged") is True:
        hc = verdict.get("hnsw_count", 0)
        sc = verdict.get("sqlite_count", n)
        return _entry("memory", False, f"HNSW index diverged ({hc}/{sc} drawers indexed)")
    return _entry("memory", True, f"palace readable ({n} drawers)")


def _rhythms_name() -> str:
    """'dreams' while Steward & Dreamer are switched on; otherwise the check is
    named for what it measures, the scheduler (heartbeat, wakes, crons)."""
    from .steward_dreamer import switched_on
    return "dreams" if switched_on() else "scheduler"


def _dreams(scheduler) -> dict:
    name = _rhythms_name()
    # A missing scheduler is a legitimate "not running", not a failure.
    if scheduler is None:
        return _entry(name, False, "rhythms not running")
    try:
        loop = scheduler._loop
        ok = loop is not None and bool(loop.is_running())
    except Exception:
        return _entry(name, False, "check failed")
    return _entry(name, ok, "rhythms running" if ok else "rhythms not running")


def _tools(tool_defs) -> dict:
    try:
        n = len(tool_defs)
    except Exception:
        return _entry("tools", False, "check failed")
    return _entry("tools", n > 0, f"{n} tools" if n > 0 else "no tools")


def _disk(data_root, disk_usage) -> dict:
    try:
        if data_root is not None:
            root = data_root
        else:
            root = os.environ.get("AEDELGARD_DATA_DIR")
            if root is None:
                root = str(Path.home())
        usage = disk_usage(str(root))
        if usage.total == 0:
            used_pct = 0
        else:
            used_pct = round(usage.used * 100 / usage.total)
        free_gb = usage.free // (1024 ** 3)
        ok = (used_pct < DISK_WARN_PCT) or (free_gb >= 10)
        detail = f"{used_pct}% used \u00b7 {free_gb} GB free"
        if not ok:
            detail += " \u2014 LOW"
        return _entry("disk", ok, detail)
    except Exception:
        return _entry("disk", False, "check failed")


def check(palace_path, palace_off: bool = False, scheduler=None,
          tool_defs=None, data_root=None, disk_usage=None) -> dict:
    """Return ``{"ready", "checks", "summary"}`` — checks in memory/dreams/tools/disk
    order. This function never raises."""
    if tool_defs is None:
        tool_defs = []
    if disk_usage is None:
        disk_usage = shutil.disk_usage
    try:
        checks = [
            _memory(palace_path, palace_off),
            _dreams(scheduler),
            _tools(tool_defs),
            _disk(data_root, disk_usage),
        ]
    except Exception:
        # Belt-and-braces: the individual checks already guard themselves, but
        # the status line must be able to trust this call unconditionally.
        checks = [_entry(_rhythms_name() if n == "dreams" else n, False, "check failed")
                  for n in _NAMES]
    failing = [c for c in checks if not c["ok"]]
    ready = not failing
    if ready:
        summary = ", ".join(c["name"] for c in checks[:-1]) + " and disk ready"
    else:
        summary = "not ready: " + ", ".join(
            f'{c["name"]} ({c["detail"]})' for c in failing)
    return {"ready": ready, "checks": checks, "summary": summary}
