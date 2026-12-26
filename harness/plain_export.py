"""THE PLAIN EXPORT — a mind as text, readable with nothing but zipfile + json.

This module holds the EXPORT half of the plain mind format (Mind Format §3,
``aedelgard-mind-format``). The import half arrives in a later job; for now
``import_plain_export`` is a stub that refuses loudly.

The format is deliberately dumb: three JSONL streams (drawers, facts,
entities), the mind's files verbatim under ``files/``, and a ``MANIFEST.json``
that names the format, the version and the counts. No embeddings, no SQLite,
no binary — a reader needs nothing but ``zipfile`` and ``json``.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import stat
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from harness import mind_sync

FORMAT = "aedelgard-mind-plain"
VERSION = 1
FILE_AREAS = ("config", "memory", "skills", "commands", "extensions")
COLLECTION_PREFIX = "mempalace_"

_PAGE = 500
_STATUSES = ("active", "superseded", "historical")


class PlainImportError(Exception):
    """Raised when a plain export cannot be imported (bad manifest, unsafe
    paths, a non-empty mind, malformed lines)."""


def import_plain_export(data_root, zip_bytes, progress=None):
    """Import a plain export into ``data_root``.

    Everything is validated before the first write: a refusal leaves the target
    directory byte-for-byte untouched (no palace dir, no KG file). Returns the
    counts of what was written.

    ``progress``, if given, is called as ``progress(done, total)`` while the
    drawers are written (recomputing their vectors is the slow part).
    """
    data_root = Path(data_root).resolve()
    plan = _validate_plain_export(data_root, zip_bytes)
    _refuse_if_not_empty(data_root)
    _clear_seed_palace(data_root)
    _write_files(data_root, plan["files"])
    _write_drawers(data_root, plan["drawers"], progress=progress)
    _write_kg(data_root, plan["entities"], plan["facts"])
    return {
        "drawers": len(plan["drawers"]),
        "facts": len(plan["facts"]),
        "entities": len(plan["entities"]),
        "files": len(plan["files"]),
    }


def _validate_plain_export(data_root: Path, zip_bytes) -> dict:
    """Parse and check the whole archive. Raises PlainImportError on any fault."""
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except (zipfile.BadZipFile, OSError) as e:
        raise PlainImportError(f"not a readable zip: {e}") from e
    with zf as z:
        infos = z.infolist()
        names = [i.filename for i in infos]
        if "MANIFEST.json" not in names:
            raise PlainImportError("MANIFEST.json is missing")
        try:
            manifest = json.loads(z.read("MANIFEST.json").decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as e:
            raise PlainImportError(f"MANIFEST.json is not valid JSON: {e}") from e
        if not isinstance(manifest, dict):
            raise PlainImportError("MANIFEST.json is not an object")
        if manifest.get("format") != FORMAT:
            raise PlainImportError("unrecognised plain format")
        if manifest.get("version") != VERSION:
            raise PlainImportError("unsupported plain format version")

        drawers = _parse_jsonl(z, "drawers.jsonl")
        facts = _parse_jsonl(z, "facts.jsonl")
        entities = _parse_jsonl(z, "entities.jsonl")

        counts = manifest.get("counts") or {}
        for key, rows in (("drawers", drawers), ("facts", facts),
                          ("entities", entities)):
            if counts.get(key) != len(rows):
                raise PlainImportError(f"manifest {key} count does not match lines")

        _check_drawers(drawers)
        _check_ids(facts, "fact")
        _check_ids(entities, "entity")

        files = _check_entries(data_root, z, infos)
        if counts.get("files") != len(files):
            raise PlainImportError("manifest files count does not match entries")

        _check_media_registry(files)

    return {"drawers": drawers, "facts": facts, "entities": entities,
            "files": files}


def _parse_jsonl(z, name: str) -> list:
    try:
        blob = z.read(name)
    except KeyError as e:
        raise PlainImportError(f"{name} is missing") from e
    rows = []
    for line in blob.decode("utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as e:
            raise PlainImportError(f"{name} has a malformed line: {e}") from e
        if not isinstance(row, dict):
            raise PlainImportError(f"{name} has a non-object line")
        rows.append(row)
    return rows


def _check_drawers(drawers) -> None:
    seen = set()
    for d in drawers:
        if not isinstance(d.get("id"), str) or not isinstance(d.get("collection"), str):
            raise PlainImportError("drawer id/collection must be strings")
        if not isinstance(d.get("text"), str):
            raise PlainImportError("drawer text must be a string")
        if not isinstance(d.get("meta"), dict):
            raise PlainImportError("drawer meta must be an object")
        key = (d["collection"], d["id"])
        if key in seen:
            raise PlainImportError(f"duplicate drawer {key}")
        seen.add(key)


def _check_ids(rows, kind: str) -> None:
    seen = set()
    for r in rows:
        rid = r.get("id")
        if not isinstance(rid, str):
            raise PlainImportError(f"{kind} id must be a string")
        if rid in seen:
            raise PlainImportError(f"duplicate {kind} id {rid}")
        seen.add(rid)


def _check_entries(data_root: Path, z, infos) -> list:
    """Validate every zip entry; return [(rel, bytes)] for the files/ entries."""
    allowed = {"MANIFEST.json", "drawers.jsonl", "facts.jsonl", "entities.jsonl"}
    files = []
    for info in infos:
        name = info.filename
        if info.is_dir():
            continue
        if name in allowed:
            continue
        if not name.startswith("files/"):
            raise PlainImportError(f"unexpected zip entry: {name}")
        if stat.S_ISLNK(info.external_attr >> 16):
            raise PlainImportError(f"symlink in zip: {name}")
        rel = name[len("files/"):]
        if not rel or "\\" in rel or rel.startswith("/"):
            raise PlainImportError(f"unsafe file path: {name}")
        parts = rel.split("/")
        if any(p in ("", ".", "..") for p in parts):
            raise PlainImportError(f"unsafe file path: {name}")
        if parts[0] not in FILE_AREAS:
            raise PlainImportError(f"file outside the mind areas: {name}")
        relpath = Path(rel)
        if mind_sync._is_excluded(relpath):
            raise PlainImportError(f"excluded file in export: {name}")
        target = data_root / relpath
        if target != data_root and data_root not in target.resolve().parents:
            raise PlainImportError(f"destination escapes memory root: {name}")
        if any(p.is_symlink() for p in [target, *target.parents]
               if p != data_root and data_root in p.parents):
            raise PlainImportError(f"destination contains a symlink: {name}")
        files.append((relpath, z.read(info)))
    return files


def _check_media_registry(files) -> None:
    """Verify content-addressed media: a 64-hex id must be sha256 of its file.

    Only records whose file is present in the export are checked; a record for
    an absent file is fine. Tombstones and malformed lines are skipped.
    """
    by_rel = {rel.as_posix(): data for rel, data in files}
    blob = by_rel.get("memory/media/registry.jsonl")
    if blob is None:
        return
    last = {}
    for line in blob.decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        mid = row.get("id")
        if isinstance(mid, str):
            last[mid] = row
    for mid, row in last.items():
        if row.get("deleted"):
            continue
        if len(mid) != 64 or any(c not in "0123456789abcdef" for c in mid):
            continue
        rel = row.get("path")
        if not isinstance(rel, str) or not rel:
            continue
        key = f"memory/media/{rel}"
        data = by_rel.get(key)
        if data is None:
            continue
        if hashlib.sha256(data).hexdigest() != mid:
            raise PlainImportError(f"media file does not match its id: {key}")


def _refuse_if_not_empty(data_root: Path) -> None:
    if not mind_sync.never_spoken_to(data_root):
        raise PlainImportError(
            "this mind is not empty: import a plain export only into an empty mind"
            " (one nobody has spoken to yet)")


def _shared_backend():
    """ONE ChromaBackend per operation (a second instance opens a second System)."""
    from harness.palace import _shared_chroma_backend
    return _shared_chroma_backend()


def _clear_seed_palace(data_root: Path) -> None:
    """Drop the first-run seed drawers so the import replaces, never mixes.

    A newborn body mines its config files at first launch and mints an index
    before anyone speaks; that seed is not a life, so the import clears it.
    """
    palace = data_root / "palace"
    if not (palace / "chroma.sqlite3").exists():
        return
    backend = _shared_backend()

    client = backend._client(str(palace))
    for name in [c.name for c in client.list_collections()]:
        if name.startswith(COLLECTION_PREFIX):
            backend.delete_collection(str(palace), name)


def _write_files(data_root: Path, files) -> None:
    for relpath, blob in files:
        dest = data_root / relpath
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(blob)


def _write_drawers(data_root: Path, drawers, progress=None) -> None:
    def _report(done, total):
        if progress is None:
            return
        try:
            progress(done, total)
        except Exception:
            pass

    total = len(drawers)
    if total == 0:
        _report(0, 0)
        return
    palace = data_root / "palace"
    by_coll = {}
    for d in drawers:
        by_coll.setdefault(d["collection"], []).append(d)
    backend = _shared_backend()
    done = 0
    for collection, rows in by_coll.items():
        coll = backend.get_or_create_collection(
            str(palace), COLLECTION_PREFIX + collection)
        for start in range(0, len(rows), 200):
            batch = rows[start:start + 200]
            ids, docs, metas = [], [], []
            for d in batch:
                meta = {k: v for k, v in d["meta"].items() if k != "status"}
                status = d["meta"].get("status")
                if status != "active" or "lifecycle_status" in d["meta"]:
                    meta["lifecycle_status"] = status
                ids.append(d["id"])
                docs.append(d["text"])
                metas.append(meta or None)
            coll.add(ids=ids, documents=docs, metadatas=metas)
            done += len(batch)
            _report(done, total)


def _write_kg(data_root: Path, entities, facts) -> None:
    from mempalace.knowledge_graph import KnowledgeGraph

    kg_path = data_root / "knowledge_graph.sqlite3"
    kg = KnowledgeGraph(db_path=str(kg_path))
    close = getattr(kg, "close", None)
    if callable(close):
        close()

    conn = sqlite3.connect(str(kg_path))
    try:
        for e in entities:
            props = e.get("properties")
            if not isinstance(props, str):
                props = json.dumps(props if props is not None else {},
                                   ensure_ascii=False)
            conn.execute(
                "INSERT OR REPLACE INTO entities (id, name, type, properties, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (e["id"], e.get("name"), e.get("type"), props, e.get("created_at")))
        cols = [r[1] for r in conn.execute("PRAGMA table_info(triples)")]
        for f in facts:
            meta = f.get("meta") or {}
            values = {
                "id": f["id"],
                "subject": meta.get("subject_id"),
                "predicate": f.get("predicate"),
                "object": meta.get("object_id"),
                "valid_from": f.get("valid_from"),
                "valid_to": f.get("valid_to"),
            }
            for k, v in meta.items():
                if k in ("subject_id", "object_id"):
                    continue
                if k in cols:
                    values[k] = v
            use = [c for c in cols if c in values]
            conn.execute(
                "INSERT OR REPLACE INTO triples (%s) VALUES (%s)"
                % (", ".join(use), ", ".join("?" for _ in use)),
                [values[c] for c in use])
        conn.commit()
    finally:
        conn.close()


# ── small helpers ───────────────────────────────────────────────────────────

def _field(result, name):
    """Read a field from a Chroma GetResult — dict-style or attribute-style."""
    if isinstance(result, dict):
        return result.get(name)
    return getattr(result, name, None)


def _collection_names(client):
    """Names of every collection in the palace, whatever the client returns."""
    try:
        colls = client.list_collections()
    except Exception:  # noqa: BLE001 - a client that cannot list has none
        return []
    names = []
    for c in colls or []:
        name = getattr(c, "name", None)
        if name is None and isinstance(c, str):
            name = c
        if name:
            names.append(name)
    return names


def _drawer_rows(palace: Path):
    """Every drawer/closet row as (collection, id, json line), sorted.

    Each line is encoded as its page is read so the page (and its dicts) can be
    dropped immediately; nothing but the text is held. Never embeddings.
    """
    from mempalace.backends.chroma import ChromaBackend

    client = ChromaBackend()._client(str(palace))
    names = sorted(n for n in _collection_names(client)
                   if n.startswith(COLLECTION_PREFIX))
    rows = []
    for name in names:
        collection = name[len(COLLECTION_PREFIX):]
        coll = ChromaBackend().get_collection(str(palace), name)
        offset = 0
        while True:
            got = coll.get(limit=_PAGE, offset=offset,
                           include=["documents", "metadatas"])
            ids = _field(got, "ids") or []
            if not ids:
                break
            docs = _field(got, "documents") or []
            metas = _field(got, "metadatas") or []
            for i, did in enumerate(ids):
                doc = docs[i] if i < len(docs) else ""
                stored = dict(metas[i] or {}) if i < len(metas) else {}
                status = stored.get("lifecycle_status")
                if status not in _STATUSES:
                    status = "active"
                meta = dict(stored)
                meta["status"] = status
                row = {
                    "id": did,
                    "collection": collection,
                    "text": doc or "",
                    "meta": meta,
                }
                rows.append((collection, did,
                             json.dumps(row, sort_keys=True, ensure_ascii=False)))
            offset += len(ids)
    rows.sort(key=lambda r: (r[0], r[1]))
    return rows, len(rows)


def _kg_conn(kg_path: Path):
    """Open the knowledge graph read-only. Returns None if it is not there."""
    if not kg_path.is_file():
        return None
    conn = sqlite3.connect(Path(kg_path).resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _table_exists(conn, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _entity_rows(conn):
    if not _table_exists(conn, "entities"):
        return []
    rows = []
    for r in conn.execute("SELECT * FROM entities"):
        raw = r["properties"]
        try:
            props = json.loads(raw or "{}")
        except (TypeError, ValueError):
            props = raw
        rows.append({
            "id": r["id"],
            "name": r["name"],
            "type": r["type"],
            "properties": props,
            "created_at": r["created_at"],
        })
    rows.sort(key=lambda e: e["id"])
    return rows


def _fact_rows(conn):
    if not _table_exists(conn, "triples"):
        return []
    names = {}
    if _table_exists(conn, "entities"):
        for r in conn.execute("SELECT id, name FROM entities"):
            names[r["id"]] = r["name"]
    rows = []
    for r in conn.execute("SELECT * FROM triples"):
        keys = r.keys()
        subject_id = r["subject"]
        object_id = r["object"]
        meta = {"subject_id": subject_id, "object_id": object_id}
        for col in keys:
            if col in ("id", "subject", "predicate", "object",
                       "valid_from", "valid_to"):
                continue
            meta[col] = r[col]
        source = (r["source_drawer_id"] if "source_drawer_id" in keys else None)
        if not source and "source_file" in keys:
            source = r["source_file"]
        if not source and "source_closet" in keys:
            source = r["source_closet"]
        rows.append({
            "id": r["id"],
            "subject": names.get(subject_id, subject_id),
            "predicate": r["predicate"],
            "object": names.get(object_id, object_id),
            "valid_from": r["valid_from"],
            "valid_to": r["valid_to"],
            "source": source or None,
            "meta": meta,
        })
    rows.sort(key=lambda f: f["id"])
    return rows


def _jsonl(rows) -> bytes:
    out = io.StringIO()
    for row in rows:
        out.write(json.dumps(row, sort_keys=True, ensure_ascii=False))
        out.write("\n")
    return out.getvalue().encode("utf-8")


def _mind_files(data_root: Path):
    """(arcname, Path) for every mind file that travels in the plain export."""
    out = []
    for f, rel in mind_sync.iter_mind_files(data_root):
        if not rel.parts or rel.parts[0] not in FILE_AREAS:
            continue
        if rel.suffix in (".sqlite3", ".sqlite", ".db"):
            continue
        out.append(("files/" + rel.as_posix(), f))
    return out


def write_plain_export(data_root, out_path) -> dict:
    """Write the plain export of the mind at ``data_root`` to ``out_path``.

    Everything streams to disk: the JSONL members are written line by line and
    the mind's files are copied straight from disk, so a large mind never needs
    a second copy in memory. Returns the manifest's counts.
    """
    data_root = Path(data_root)
    palace = data_root / "palace"
    kg_path = data_root / "knowledge_graph.sqlite3"

    drawers, drawer_count = _drawer_rows(palace) if palace.is_dir() else ([], 0)

    conn = _kg_conn(kg_path)
    try:
        entities = _entity_rows(conn) if conn is not None else []
        facts = _fact_rows(conn) if conn is not None else []
    finally:
        if conn is not None:
            conn.close()

    mind_id = mind_sync.mind_identity(data_root)
    files = _mind_files(data_root)

    manifest = {
        "format": FORMAT,
        "version": VERSION,
        "mind_id": mind_id,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "body_version": os.environ.get("AEDELGARD_BODY_VERSION") or "dev",
        "counts": {
            "drawers": drawer_count,
            "facts": len(facts),
            "entities": len(entities),
            "files": len(files),
        },
    }

    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        with z.open("drawers.jsonl", "w") as member:
            for _collection, _id, line in drawers:
                member.write(line.encode("utf-8") + b"\n")
        with z.open("facts.jsonl", "w") as member:
            for row in facts:
                member.write(json.dumps(row, sort_keys=True,
                                        ensure_ascii=False).encode("utf-8") + b"\n")
        with z.open("entities.jsonl", "w") as member:
            for row in entities:
                member.write(json.dumps(row, sort_keys=True,
                                        ensure_ascii=False).encode("utf-8") + b"\n")
        for arcname, path in files:
            z.write(path, arcname)
        z.writestr("MANIFEST.json",
                   json.dumps(manifest, sort_keys=True, ensure_ascii=False))
    return manifest["counts"]


def build_plain_export(data_root) -> bytes:
    """Build the plain export of the mind at ``data_root`` as zip bytes."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "plain.zip"
        write_plain_export(data_root, out)
        return out.read_bytes()
