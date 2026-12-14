"""THE SPILL (docs/SPEC_spill.md): big tool results kept locally, the
conversation carries a handle.

A result over the threshold is written to a local SQLite store
(`<data_root>/local/spill.sqlite3`) and replaced in the conversation by its
head, its tail and a marker naming the id. The mind reads the rest on demand
with the `spill_read` tool.

The store is body-local and derived: it never rides in the mind zip and losing
it loses only old tool output. Nothing here ever raises — on any failure the
caller simply gets the original text back.
"""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import time
from pathlib import Path

_DEFAULT_THRESHOLD = 4500
# Brains whose wiring caches automatically re-read kept text at cache price,
# so spill later. Equal to the agent's 15,000 hard cut: nothing in between
# is ever cut without a spill.
_CACHED_THRESHOLD = 15000
_DEFAULT_READ = 4000
_MAX_READ = 12000
_HEAD = 2000
_TAIL = 1500
_MAX_FIND_LINES = 200
_PRUNE_DAYS = 14

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS spills ("
    "id TEXT PRIMARY KEY, text TEXT NOT NULL, tool TEXT, turn TEXT, "
    "channel TEXT, created REAL)"
)
_READS = ("CREATE TABLE IF NOT EXISTS reads ("
          "id TEXT NOT NULL, kind TEXT, created REAL)")
_HANDLE = re.compile(r"\[SPILL [0-9a-f]{12}\]")


def _db_path(data_root) -> Path:
    """The store's path: `<data_root>/local/spill.sqlite3`."""
    return Path(data_root) / "local" / "spill.sqlite3"


def _threshold(threshold) -> int:
    if threshold is not None:
        try:
            return int(threshold)
        except (TypeError, ValueError):
            pass
    raw = os.environ.get("AEDELGARD_SPILL_THRESHOLD")
    if raw is not None and raw != "":
        try:
            return int(raw)
        except (TypeError, ValueError):
            pass
    return _DEFAULT_THRESHOLD


def threshold_for(caching):
    """Threshold for a brain from Aedelsten's `caching` field: the higher
    cached one for "automatic", else None (env, then the default). The env
    override always wins."""
    if os.environ.get("AEDELGARD_SPILL_THRESHOLD"):
        return None
    return _CACHED_THRESHOLD if caching == "automatic" else None


def is_spilled(text) -> bool:
    """True when `text` carries a `[SPILL <id>]` handle."""
    return isinstance(text, str) and _HANDLE.search(text) is not None


def _disabled() -> bool:
    return os.environ.get("AEDELGARD_SPILL", "1") == "0"


def _open_store(data_root) -> sqlite3.Connection:
    """Open (creating if needed) the store, private on POSIX. Raises on error."""
    p = _db_path(data_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=5)
    conn.execute(_SCHEMA)
    conn.execute(_READS)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return conn


def _prune_conn(conn, max_age_days, now) -> int:
    cutoff = float(now) - float(max_age_days) * 86400
    cur = conn.execute("DELETE FROM spills WHERE created < ?", (cutoff,))
    conn.execute("DELETE FROM reads WHERE created < ?", (cutoff,))
    return max(0, int(cur.rowcount))


def _marker(sid: str, total: int) -> str:
    return (
        f"\n\n[SPILL {sid}] {total:,} chars of tool output kept locally — "
        f"read more with spill_read(id=\"{sid}\", offset={_HEAD}, "
        f"length={_DEFAULT_READ}) or find=\"...\".\n\n"
    )


def maybe_spill(data_root, text, *, tool="", turn="", channel="",
                threshold=None) -> str:
    """Keep `text` locally when it is big; return head+marker+tail, else `text`."""
    try:
        if not isinstance(text, str):
            return text
        if _disabled():
            return text
        if len(text) <= _threshold(threshold):
            return text
        sid = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
        now = time.time()
        conn = _open_store(data_root)
        try:
            conn.execute(
                "INSERT OR IGNORE INTO spills "
                "(id, text, tool, turn, channel, created) VALUES (?,?,?,?,?,?)",
                (sid, text, str(tool), str(turn), str(channel), now),
            )
            conn.commit()
            _prune_conn(conn, _PRUNE_DAYS, now)
            conn.commit()
        finally:
            conn.close()
        return text[:_HEAD] + _marker(sid, len(text)) + text[-_TAIL:]
    except Exception:
        return text


def _read_store(data_root, sid):
    """Return the stored text for `sid`, or None (never raises)."""
    try:
        p = _db_path(data_root)
        if not p.exists():
            return None
        conn = sqlite3.connect(str(p), timeout=5)
        try:
            row = conn.execute("SELECT text FROM spills WHERE id = ?",
                               (str(sid),)).fetchone()
        finally:
            conn.close()
        return row[0] if row else None
    except Exception:
        return None


def _log_read(data_root, sid, kind) -> None:
    """Record one read-back, so the read-back rate can be measured."""
    try:
        conn = _open_store(data_root)
        try:
            conn.execute("INSERT INTO reads (id, kind, created) VALUES (?,?,?)",
                         (str(sid), kind, time.time()))
            conn.commit()
        finally:
            conn.close()
    except Exception:
        pass


def _find(text: str, sid: str, needle: str) -> str:
    low = needle.lower()
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        if low in line.lower():
            out.append(f"{i}: {line}")
            if len(out) >= _MAX_FIND_LINES:
                break
    if not out:
        return f"[spill {sid}] no line matches {needle!r}"
    return (f"[spill {sid} find {needle!r}] {len(out)} line(s)\n"
            + "\n".join(out))


def read(data_root, sid, offset=0, length=_DEFAULT_READ, find=None) -> str:
    """Return a slice (or matching lines) of one spilled result."""
    try:
        text = _read_store(data_root, sid)
        if text is None:
            return f"[spill] no spill {sid}"
        total = len(text)
        if find is not None and str(find).strip():
            _log_read(data_root, sid, "find")
            return _find(text, sid, str(find))
        _log_read(data_root, sid, "page")
        try:
            off = int(offset)
        except (TypeError, ValueError):
            off = 0
        if off < 0:
            off = 0
        try:
            ln = int(length)
        except (TypeError, ValueError):
            ln = _DEFAULT_READ
        if ln < 1:
            ln = 1
        if ln > _MAX_READ:
            ln = _MAX_READ
        if off >= total:
            off = total
        end = min(off + ln, total)
        return f"[spill {sid} chars {off}-{end} of {total}]\n{text[off:end]}"
    except Exception:
        return f"[spill] no spill {sid}"


def prune(data_root, max_age_days: int = _PRUNE_DAYS, now=None) -> int:
    """Delete rows older than `max_age_days`; return how many went."""
    try:
        p = _db_path(data_root)
        if not p.exists():
            return 0
        now = time.time() if now is None else float(now)
        conn = sqlite3.connect(str(p), timeout=5)
        try:
            n = _prune_conn(conn, max_age_days, now)
            conn.commit()
        finally:
            conn.close()
        return n
    except Exception:
        return 0


def stats(data_root) -> dict:
    """{"count", "chars", "reads", "read_spills"} for the store — zeros when
    there is none. read_spills / count is the read-back rate."""
    zero = {"count": 0, "chars": 0, "reads": 0, "read_spills": 0}
    try:
        p = _db_path(data_root)
        if not p.exists():
            return zero
        conn = _open_store(data_root)
        try:
            row = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(LENGTH(text)), 0) FROM spills"
            ).fetchone()
            rd = conn.execute("SELECT COUNT(*), COUNT(DISTINCT id) FROM reads"
                              " WHERE id IN (SELECT id FROM spills)").fetchone()
        finally:
            conn.close()
        return {"count": int(row[0]), "chars": int(row[1]),
                "reads": int(rd[0]), "read_spills": int(rd[1])}
    except Exception:
        return zero
