"""HNSW quarantine guard & orphan healer — protects against false quarantines
during active mines and heals unindexed SQLite->HNSW orphans.

During an active `mempalace mine`, ChromaDB flushes new HNSW segment metadata
(`index_metadata.pickle`) *mid-write*. The mempalace quarantine logic sees a
fresh-but-unpickleable file and treats it as corrupt, renaming the segment to
`.corrupt-*` and starting a fresh tiny segment. This guard prevents that false
positive by patching `mempalace.backends.chroma.quarantine_invalid_hnsw_metadata`
to skip segments whose metadata was written within a freshness window.

Companion functions:
1. `restore_falsely_quarantined_hnsw(palace_path)` — recovers a healthy `.corrupt-*`
   segment when its replacement holds far fewer elements, and immediately heals any
   drawers that were written into the replacement segment while quarantined.
2. `find_unindexed_hnsw_orphans(palace_path, collection_name)` — detects drawers
   present in SQLite `embeddings` that are absent from BOTH `index_metadata.pickle`
   (`id_to_label`) and the replayable `embeddings_queue` (`seq_id > vec_max_seq`
   with `vector IS NOT NULL`). Even when total count difference is below the 2,000
   flush-lag threshold, unreplayable orphans cause filtered ChromaDB queries to
   fail with `InternalError: Error executing plan: Internal error: Error finding id`.
3. `heal_unindexed_hnsw_orphans(palace_path, collection_name)` — re-upserts any
   unindexed orphans from their authoritative SQLite `documents` + `metadatas`.
4. `read_palace_queue_pending(db, tables, chroma_db)` — reports the unflushed
   `embeddings_queue` depth (real SQLite->HNSW write lag) for the
   `mempalace_drawers` VECTOR segment, and prunes stale `acquire_write` rows.
"""

import logging
import os
import pickle  # noqa: F401  # kept for API compat; never used to load untrusted data
import sqlite3
import time
from pathlib import Path

from . import palace_io

log = logging.getLogger("aedelgard.palace.hnsw_guard")

_DEFAULT_FRESH_WINDOW_SEC = 30.0
_original_quarantine_fn = None
_original_stale_fn = None
_fresh_window_sec = _DEFAULT_FRESH_WINDOW_SEC
_guard_installed = False


def _is_backup_segment_name(name: str) -> bool:
    """Return True for non-active backup/quarantine segment directory names."""
    return (
        name.startswith(".")
        or name.endswith(".corrupt")
        or ".corrupt-" in name
        or ".restored-" in name
        or ".drift-" in name
    )


def _has_fresh_segment(palace_dir: Path, now: float, window_sec: float) -> bool:
    """Return True if any active segment has metadata written within `window_sec`."""
    for seg_dir in palace_dir.iterdir():
        if not seg_dir.is_dir() or _is_backup_segment_name(seg_dir.name):
            continue
        meta_path = seg_dir / "index_metadata.pickle"
        if not meta_path.is_file():
            continue
        try:
            mtime = meta_path.stat().st_mtime
        except OSError:
            continue
        if now - mtime < window_sec:
            log.debug(
                "HNSW guard: skipping fresh segment %s (age=%.1fs)",
                seg_dir.name,
                now - mtime,
            )
            return True
    return False


def install_hnsw_quarantine_guard(fresh_window_sec: float = 30.0) -> None:
    """Install the HNSW quarantine guard onto `mempalace.backends.chroma`."""
    global _original_quarantine_fn, _original_stale_fn, _fresh_window_sec, _guard_installed

    if _guard_installed:
        _fresh_window_sec = fresh_window_sec
        return

    try:
        import mempalace.backends.chroma as mc
    except ImportError as e:
        log.warning(f"Cannot install HNSW quarantine guard: mempalace not available: {e}")
        return

    _original_quarantine_fn = mc.quarantine_invalid_hnsw_metadata
    _original_stale_fn = getattr(mc, "quarantine_stale_hnsw", None)
    _fresh_window_sec = fresh_window_sec

    def _guarded_quarantine(palace_path: str) -> list[str]:
        try:
            palace_dir = Path(palace_path)
            if not palace_dir.is_dir():
                return []
            if _has_fresh_segment(palace_dir, time.time(), _fresh_window_sec):
                return []
            return _original_quarantine_fn(palace_path)
        except Exception as e:
            log.warning(f"HNSW quarantine guard failed, delegating to original: {e}")
            if _original_quarantine_fn:
                return _original_quarantine_fn(palace_path)
            return []

    mc.quarantine_invalid_hnsw_metadata = _guarded_quarantine
    _guard_installed = True
    log.info(f"HNSW quarantine guard installed (fresh_window_sec={_fresh_window_sec})")


def _resolve_palace_path(palace_path: str | None) -> str:
    if palace_path is not None:
        return str(palace_path)
    return os.environ.get("MEMPALACE_PATH", str(Path.home() / ".mempalace" / "palace"))


def _load_pickle_id_to_label(pickle_path: Path) -> dict | None:
    """Load `id_to_label` mapping from `index_metadata.pickle` safely."""
    if not pickle_path.is_file():
        return None
    try:
        import mempalace.backends.chroma as mc
        pd = mc._SafePersistentDataUnpickler.load(str(pickle_path))
    except Exception as e:
        # No raw unpickling fallback here: that would re-introduce arbitrary code
        # execution via crafted `index_metadata.pickle` files. Refusing is safer
        # than loading untrusted metadata (callers treat None as "unavailable").
        log.warning(
            "HNSW guard: refusing to load %s via safe unpickler (%s: %s)",
            pickle_path,
            type(e).__name__,
            e,
        )
        return None
    if isinstance(pd, dict):
        id_to_label = pd.get("id_to_label")
    else:
        id_to_label = getattr(pd, "id_to_label", None)
    return id_to_label if isinstance(id_to_label, dict) else None


def _query_segment_ids(conn: sqlite3.Connection, collection_name: str) -> tuple[str | None, str | None]:
    """Return `(vector_segment_id, metadata_segment_id)` for `collection_name`."""
    rows = conn.execute(
        """
        SELECT s.scope, s.id
        FROM segments s
        JOIN collections c ON s.collection = c.id
        WHERE c.name = ?
        """,
        (collection_name,),
    ).fetchall()
    vec_seg = None
    meta_seg = None
    for scope, seg_id in rows:
        if scope == "VECTOR":
            vec_seg = seg_id
        elif scope == "METADATA":
            meta_seg = seg_id
    return vec_seg, meta_seg


@palace_io.locked
def find_unindexed_hnsw_orphans(
    palace_path: str | None = None,
    collection_name: str = "mempalace_drawers",
) -> list[str]:
    """Return sorted `embedding_id`s present in SQLite `embeddings` that are absent
    from BOTH `<vec_seg>/index_metadata.pickle` (`id_to_label`) and the replayable
    `embeddings_queue` (`seq_id > vec_max_seq AND vector IS NOT NULL`).
    """
    resolved = _resolve_palace_path(palace_path)
    palace_dir = Path(resolved)
    db_path = palace_dir / "chroma.sqlite3"
    if not db_path.is_file():
        return []
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
        try:
            vec_seg, meta_seg = _query_segment_ids(conn, collection_name)
            if not vec_seg or not meta_seg:
                return []
            id_to_label = _load_pickle_id_to_label(palace_dir / vec_seg / "index_metadata.pickle")
            if id_to_label is None:
                return []
            max_row = conn.execute(
                "SELECT seq_id FROM max_seq_id WHERE segment_id = ?",
                (vec_seg,),
            ).fetchone()
            vec_max_seq = int(max_row[0]) if (max_row and max_row[0] is not None) else 0
            q_rows = conn.execute(
                "SELECT id FROM embeddings_queue WHERE seq_id > ? AND vector IS NOT NULL",
                (vec_max_seq,),
            ).fetchall()
            replayable_ids = {r[0] for r in q_rows}
            emb_rows = conn.execute(
                "SELECT embedding_id FROM embeddings WHERE segment_id = ?",
                (meta_seg,),
            ).fetchall()
            return sorted(
                r[0]
                for r in emb_rows
                if r[0] not in id_to_label and r[0] not in replayable_ids
            )
        finally:
            conn.close()
    except Exception as e:
        log.debug(f"find_unindexed_hnsw_orphans failed on {resolved}: {e}")
        return []


def _chroma_sqlite_file(chroma_db: str | None) -> str | None:
    """Return the `chroma.sqlite3` file path for `chroma_db` (file or palace dir)."""
    if not chroma_db:
        return None
    path = Path(str(chroma_db))
    if path.is_dir():
        path = path / "chroma.sqlite3"
    return str(path)


@palace_io.locked
def _prune_stale_acquire_write(
    db: sqlite3.Connection,
    chroma_db: str | None,
    max_rows: int = 100,
) -> None:
    """Best-effort `DELETE FROM acquire_write WHERE id > 1` via a short write connection.

    Only prunes once the lock table has grown past `max_rows` (> 100 rows by
    default): a handful of live lock rows is a normal palace, not a leak, and
    the read-only queue probe must not turn into a writer for them.
    """
    try:
        count = db.execute("SELECT COUNT(*) FROM acquire_write").fetchone()[0]
    except Exception as e:
        log.debug(f"acquire_write count unavailable: {e}")
        return
    if not count or int(count) <= max_rows:
        return
    target = _chroma_sqlite_file(chroma_db)
    if not target:
        return
    try:
        wconn = sqlite3.connect(target, timeout=1.0)
        try:
            wconn.execute("DELETE FROM acquire_write WHERE id > 1")
            wconn.commit()
        finally:
            wconn.close()
        log.info(f"Pruned stale acquire_write lock rows (id > 1) in {target}")
    except Exception as e:
        log.debug(f"acquire_write prune failed on {target}: {e}")


def _count_unflushed_embeddings(db: sqlite3.Connection, tables: set[str]) -> int:
    """Return unflushed `embeddings_queue` depth (`seq_id > vec_max_seq`) for drawers."""
    if "embeddings_queue" not in tables:
        return 0
    vec_max_seq = None
    col_id = None
    if "segments" in tables and "collections" in tables and "max_seq_id" in tables:
        try:
            vec_seg, _meta_seg = _query_segment_ids(db, "mempalace_drawers")
            if vec_seg:
                row = db.execute(
                    "SELECT seq_id FROM max_seq_id WHERE segment_id = ?", (vec_seg,)
                ).fetchone()
                if row and row[0] is not None:
                    vec_max_seq = int(row[0])
                # Get the collection id for 'mempalace_drawers' for topic filtering
                col_row = db.execute(
                    "SELECT id FROM collections WHERE name = 'mempalace_drawers'"
                ).fetchone()
                if col_row and col_row[0]:
                    col_id = str(col_row[0])
        except Exception as e:
            log.debug(f"embeddings_queue segment lookup failed: {e}")

    # Check if topic column exists, has at least one non-empty value,
    # and that value contains the collection id (indicating proper topic filtering)
    has_topic_col = False
    topic_contains_col_id = False
    try:
        cols = db.execute("PRAGMA table_info(embeddings_queue)").fetchall()
        for c in cols:
            if c[1] == "topic":  # c[1] is column name
                has_topic_col = True
                break
        if has_topic_col and col_id:
            topic_row = db.execute(
                "SELECT 1 FROM embeddings_queue WHERE topic IS NOT NULL AND topic != '' AND topic LIKE ? LIMIT 1",
                (f"%{col_id}%",),
            ).fetchone()
            topic_contains_col_id = topic_row is not None
    except Exception:
        pass

    # Only apply topic filter if topics actually contain the collection id
    apply_topic_filter = has_topic_col and topic_contains_col_id and col_id

    if vec_max_seq is None:
        if apply_topic_filter:
            return int(
                db.execute(
                    "SELECT COUNT(*) FROM embeddings_queue WHERE topic LIKE ?",
                    (f"%{col_id}%",),
                ).fetchone()[0]
            )
        return int(db.execute("SELECT COUNT(*) FROM embeddings_queue").fetchone()[0])

    if apply_topic_filter:
        return int(
            db.execute(
                "SELECT COUNT(*) FROM embeddings_queue WHERE seq_id > ? AND topic LIKE ?",
                (vec_max_seq, f"%{col_id}%"),
            ).fetchone()[0]
        )
    return int(
        db.execute(
            "SELECT COUNT(*) FROM embeddings_queue WHERE seq_id > ?", (vec_max_seq,)
        ).fetchone()[0]
    )


def read_palace_sync_threshold(
    db: sqlite3.Connection,
    tables: set[str],
    default: int = 1000,
    collection_name: str = "mempalace_drawers",
) -> int:
    """Return `hnsw:sync_threshold` for `collection_name`, else `default`.

    Reads the per-collection override from `collection_metadata` (joined to
    `collections` by name). Missing tables/rows/values, non-positive values and
    any query error all fall back to `default` — this probe never raises.
    """
    try:
        if "collection_metadata" not in tables or "collections" not in tables:
            return default
        row = db.execute(
            """
            SELECT cm.int_value
            FROM collection_metadata cm
            JOIN collections c ON c.id = cm.collection_id
            WHERE c.name = ? AND cm.key = 'hnsw:sync_threshold'
            """,
            (collection_name,),
        ).fetchone()
        if row and row[0] is not None and int(row[0]) > 0:
            return int(row[0])
    except Exception as e:
        log.debug(f"read_palace_sync_threshold failed: {e}")
    return default


def read_palace_queue_pending(
    db: sqlite3.Connection,
    tables: set[str],
    chroma_db: str | None = None,
) -> int:
    """Return the unflushed `embeddings_queue` depth for `mempalace_drawers`.

    `acquire_write` rows are only ChromaDB write locks, not pending work, so stale
    rows (`id > 1`) are pruned best-effort via a short write connection to
    `chroma_db` instead of being reported as queue depth. The prune only fires
    once `COUNT(*) > 100` — below that the probe stays 100% read-only.
    """
    if "acquire_write" in tables:
        _prune_stale_acquire_write(db, chroma_db)
    try:
        return _count_unflushed_embeddings(db, tables)
    except Exception as e:
        log.debug(f"read_palace_queue_pending failed: {e}")
        return 0


def _open_chroma_collection(palace_path: str, collection_name: str):
    """Open the underlying ChromaDB collection for `palace_path`."""
    from mempalace.palace import get_collection
    return get_collection(palace_path, collection_name, create=False)


def _get_result_field(result, key: str) -> list:
    """Return `key` from a dict-like or attribute-bearing ChromaDB `GetResult`."""
    try:
        value = result.get(key) if isinstance(result, dict) else getattr(result, key, None)
    except Exception:
        value = None
    return list(value) if value else []


@palace_io.locked
def flush_palace_hnsw_if_needed(
    palace_path: str | None = None,
    threshold: int | None = None,
    collection_name: str = "mempalace_drawers",
) -> dict:
    """Flush HNSW WAL by re-upserting one record if unflushed queue exceeds threshold.

    Opens `chroma.sqlite3` read-only, measures `before` via `read_palace_queue_pending`.
    When `threshold` is None the collection's `hnsw:sync_threshold` metadata override
    is used (falling back to 1000). If `before <= effective_threshold`, returns
    without calling `_open_chroma_collection`. Otherwise opens the collection,
    fetches one existing record via `col.get(limit=1, include=['documents',
    'metadatas'])` (MemPalace's `ChromaCollection` has no `peek()`), and if
    ids/documents exist, re-upserts them to trigger a WAL flush. Re-measures
    `after` and returns the flush result.

    All exceptions are caught, logged at WARNING, and returned in the result dict.
    """
    resolved = _resolve_palace_path(palace_path)
    db_path = Path(resolved) / "chroma.sqlite3"
    effective_threshold = int(threshold) if threshold is not None else 1000
    if not db_path.is_file():
        return {
            "flushed": False,
            "before": 0,
            "after": 0,
            "threshold": effective_threshold,
            "error": "chroma.sqlite3 not found",
        }

    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if threshold is None:
                effective_threshold = read_palace_sync_threshold(
                    conn, tables, default=1000, collection_name=collection_name
                )
            before = read_palace_queue_pending(conn, tables, str(db_path))
        finally:
            conn.close()
    except Exception as e:
        log.warning(f"flush_palace_hnsw_if_needed: failed to read queue pending on {resolved}: {e}")
        return {
            "flushed": False,
            "before": 0,
            "after": 0,
            "threshold": effective_threshold,
            "error": str(e),
        }

    if before <= effective_threshold:
        return {
            "flushed": False,
            "before": before,
            "after": before,
            "threshold": effective_threshold,
            "reason": "below_threshold",
        }

    try:
        col = _open_chroma_collection(resolved, collection_name)
        got = col.get(limit=1, include=["documents", "metadatas"])
        got_ids = _get_result_field(got, "ids")
        got_docs = _get_result_field(got, "documents")
        got_metas = _get_result_field(got, "metadatas")
        if got_ids and got_docs:
            col.upsert(ids=got_ids, documents=got_docs, metadatas=got_metas)

        # Re-measure after flush
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            after = read_palace_queue_pending(conn, tables, str(db_path))
        finally:
            conn.close()

        return {
            "flushed": after < before,
            "before": before,
            "after": after,
            "threshold": effective_threshold,
        }
    except Exception as e:
        log.warning(f"flush_palace_hnsw_if_needed: flush failed on {resolved}: {e}")
        return {
            "flushed": False,
            "before": before,
            "after": before,
            "threshold": effective_threshold,
            "error": str(e),
        }


@palace_io.locked
def heal_unindexed_hnsw_orphans(
    palace_path: str | None = None,
    collection_name: str = "mempalace_drawers",
    batch_size: int = 64,
) -> dict:
    """Re-upsert any unindexed SQLite->HNSW orphan drawers so their vectors are
    queued in `embeddings_queue` (`seq_id > vec_max_seq`) and indexed in HNSW.
    """
    resolved = _resolve_palace_path(palace_path)
    orphans = find_unindexed_hnsw_orphans(resolved, collection_name)
    if not orphans:
        return {"healed": False, "healed_count": 0, "orphan_ids": []}

    healed_count = 0
    try:
        col = _open_chroma_collection(resolved, collection_name)
        step = max(1, int(batch_size))
        for idx in range(0, len(orphans), step):
            batch = orphans[idx : idx + step]
            got = col.get(ids=batch, include=["documents", "metadatas"])
            got_ids = got.get("ids") or []
            got_docs = got.get("documents") or []
            got_metas = got.get("metadatas") or []
            if not got_ids or not got_docs:
                continue
            col.upsert(ids=got_ids, documents=got_docs, metadatas=got_metas)
            healed_count += len(got_ids)
        try:
            import mempalace.backends.chroma as mc
            mc.reset_hnsw_capacity_cache()
        except Exception:
            pass
        log.info(
            "Healed %d/%d unindexed HNSW orphan(s) in %s (%s)",
            healed_count,
            len(orphans),
            resolved,
            collection_name,
        )
    except Exception as e:
        log.warning(f"Failed to heal unindexed HNSW orphans in {resolved}: {e}")
        return {"healed": False, "healed_count": healed_count, "orphan_ids": orphans, "error": str(e)}

    return {
        "healed": healed_count > 0,
        "healed_count": healed_count,
        "orphan_ids": orphans,
    }


def _segment_element_count(mc, seg_dir: Path) -> int | None:
    """Return element count from `seg_dir / index_metadata.pickle` via `mc`."""
    meta = mc._SafePersistentDataUnpickler.load(str(seg_dir / "index_metadata.pickle"))
    _, fields = mc._persisted_metadata_fields(meta)
    return len(fields) if isinstance(fields, dict) else 0


def _try_restore_one_corrupt_dir(mc, palace_dir: Path, corrupt_dir: Path) -> tuple[int, int, str]:
    """Attempt to restore one `.corrupt-*` segment directory. Returns `(restored, replaced, detail)`."""
    base_name = corrupt_dir.name
    if ".corrupt-" in base_name:
        base_name = base_name.split(".corrupt-")[0]
    elif base_name.endswith(".corrupt"):
        base_name = base_name[:-8]

    active_dir = palace_dir / base_name
    if not active_dir.is_dir():
        return 0, 0, f"{corrupt_dir.name}: no active replacement found"

    try:
        if not mc._segment_appears_healthy(str(corrupt_dir)):
            return 0, 0, f"{corrupt_dir.name}: not healthy"
        corrupt_total = _segment_element_count(mc, corrupt_dir)
        active_total = _segment_element_count(mc, active_dir)
    except Exception as e:
        return 0, 0, f"{corrupt_dir.name}: inspection failed: {e}"

    if corrupt_total < active_total * 2 or corrupt_total < active_total + 10:
        return 0, 0, f"{corrupt_dir.name}: not significantly larger ({corrupt_total} vs {active_total})"

    try:
        timestamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        restored_aside = palace_dir / f".restored-{base_name}-{timestamp}"
        active_dir.rename(restored_aside)
        corrupt_dir.rename(active_dir)
        mc.reset_hnsw_capacity_cache()
        log.info(f"HNSW restore: {corrupt_dir.name} -> {base_name} ({corrupt_total} elements, replaced {active_total})")
        return corrupt_total, active_total, f"{corrupt_dir.name}: RESTORED ({corrupt_total} elements, replaced {active_total})"
    except Exception as e:
        log.warning(f"HNSW restore failed for {corrupt_dir.name}: {e}")
        return 0, 0, f"{corrupt_dir.name}: restore failed: {e}"


def restore_falsely_quarantined_hnsw(palace_path: str | None = None) -> dict:
    """Recover healthy segments that were falsely quarantined during a mine."""
    import mempalace.backends.chroma as mc

    resolved = _resolve_palace_path(palace_path)
    palace_dir = Path(resolved)
    if not palace_dir.is_dir():
        return {"restored": False, "restored_count": 0, "replaced_count": 0, "details": ["palace not found"]}

    restored_count = 0
    replaced_count = 0
    details = []

    corrupt_dirs = [
        entry
        for entry in palace_dir.iterdir()
        if entry.is_dir() and (entry.name.endswith(".corrupt") or ".corrupt-" in entry.name)
    ]

    for corrupt_dir in corrupt_dirs:
        r_cnt, rep_cnt, msg = _try_restore_one_corrupt_dir(mc, palace_dir, corrupt_dir)
        details.append(msg)
        if r_cnt > 0:
            restored_count = r_cnt
            replaced_count = rep_cnt

    if restored_count > 0:
        heal_unindexed_hnsw_orphans(resolved, "mempalace_drawers")

    return {
        "restored": restored_count > 0,
        "restored_count": restored_count,
        "replaced_count": replaced_count,
        "details": details,
    }


def query_collection_with_orphan_heal(
    backend_fn,
    heal_fn,
    palace_path: str,
    query: str,
    n_results: int,
    where: dict,
) -> dict:
    """Run a scoped ChromaDB query; if it fails with 'Error finding id', heal
    unindexed HNSW orphans once and retry."""
    coll = backend_fn().get_collection(palace_path, "mempalace_drawers")
    try:
        return coll._collection.query(query_texts=[query], n_results=n_results, where=where)
    except Exception as exc:
        if "Error finding id" not in str(exc):
            raise
        heal_fn(palace_path, "mempalace_drawers")
        coll = backend_fn().get_collection(palace_path, "mempalace_drawers")
        return coll._collection.query(query_texts=[query], n_results=n_results, where=where)


def prune_stale_chroma_locks(palace_path: str) -> int:
    """Best-effort prune of stale ChromaDB write-lock rows in ``chroma.sqlite3``.

    Only writes once ``acquire_write`` exceeds the 100-row threshold. Never raises.
    """
    target = None
    try:
        target = _chroma_sqlite_file(palace_path)
        if not target or not Path(target).exists():
            return 0

        def _lock_rows() -> int:
            conn = sqlite3.connect(target, timeout=1.0)
            try:
                return int(conn.execute("SELECT COUNT(*) FROM acquire_write").fetchone()[0])
            finally:
                conn.close()

        before = _lock_rows()
        if before <= 100:
            return 0
        conn = sqlite3.connect(target, timeout=1.0)
        try:
            _prune_stale_acquire_write(conn, target)
        finally:
            conn.close()
        pruned = max(0, before - _lock_rows())
        if pruned:
            log.info(f"Pruned {pruned} stale chroma lock row(s) in {target}")
        return pruned
    except Exception as e:
        log.debug(f"stale chroma lock prune skipped ({target}): {e}")
        return 0
