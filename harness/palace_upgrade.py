"""THE UPGRADE: move an overlay-era palace onto the memory library this body runs.

Every palace written before the move to upstream mempalace 3.12 was written by
a patched 3.8 and carries no engine marker (harness/palace_engine.py). Opening
it with 3.12 changes it in place, one way. So before anything opens it, at
startup, this module:

  1. preflight: counts drawers, KG facts and bytes; checks the stored vectors
     are 384-dim (MiniLM, the model every palace so far was built with) and
     that there is 1.2x the palace size free;
  2. backup: copies palace/, knowledge_graph.sqlite3 and corridors.json to
     <data root>/backups/pre-<library>-<time>/ byte for byte (nothing has them
     open yet), writes a sha256 manifest, and re-reads the copy against it;
  3. open and verify: opens the palace with this library, the drawer count
     must equal the preflight count exactly, records the embedder (minilm) on
     the palace, and one drawer must find itself by its own vector;
  4. marks the palace (palace_engine.mark), recording the backup path.

On any failure or cancel it moves the touched palace aside, puts the backup
back, checks it against the manifest, and leaves a flag that keeps the palace
closed (palace_engine.check) until an upgrade succeeds. Recall then falls back
to the journal. Nothing is ever deleted: the backup stays until the user
removes it.

The KG repair (names and models the 3.8 overlay filed as closed) is listed for
the user to approve in Tower, never applied here: see kg_candidates/kg_apply.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import threading
import time
from pathlib import Path

from . import palace_engine

log = logging.getLogger("aedelgard.palace.upgrade")

FAILED_FLAG = palace_engine.UPGRADE_FAILED_FLAG
MANIFEST = "manifest.json"
LEDGER = "kg_repair_ledger.jsonl"
KG_FILE = "knowledge_graph.sqlite3"
CORRIDORS_FILE = "corridors.json"
COLLECTION = "mempalace_drawers"
MINILM_DIM = 384
DISK_FACTOR = 1.2
CHUNK = 4 * 1024 * 1024
STEPS = ("Checking", "Saving a copy", "Checking the copy", "Opening", "Verifying")


class UpgradeError(RuntimeError):
    """The upgrade stopped; the message is for the user."""


class Cancelled(UpgradeError):
    pass


# ── what needs doing ───────────────────────────────────────────────────────

def _version(text):
    return palace_engine._version(text)


def needs_upgrade(palace_dir) -> bool:
    """An existing palace this library has not yet taken over: no marker, or a
    marker from an older major.minor. A fresh (empty) palace needs nothing."""
    palace_dir = Path(palace_dir)
    if (palace_dir.parent / ".palace-upgrade-pending").exists():
        return True
    if not (palace_dir / "chroma.sqlite3").is_file():
        return False
    marker = palace_engine.read_marker(palace_dir)
    if not marker:
        return True
    theirs, ours = _version(marker.get("library_version")), _version(palace_engine.installed_version())
    return bool(theirs and ours and theirs < ours)


def _tree_files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file())


def _not_bookkeeping_count(db: sqlite3.Connection) -> int:
    from .palace_map import NOT_BOOKKEEPING
    return db.execute(
        "SELECT COUNT(*) FROM embeddings x JOIN segments s ON s.id = x.segment_id"
        " JOIN collections c ON c.id = s.collection WHERE c.name = ? AND " + NOT_BOOKKEEPING,
        (COLLECTION,)).fetchone()[0]


def inspect(palace_dir) -> dict:
    """Read-only facts about the palace, straight from its SQLite files."""
    palace_dir = Path(palace_dir)
    root = palace_dir.parent
    files = _tree_files(palace_dir)
    extra = [root / n for n in (KG_FILE, CORRIDORS_FILE) if (root / n).is_file()]
    info = {"palace": str(palace_dir), "bytes": sum(f.stat().st_size for f in files + extra),
            "drawers": 0, "dimension": None, "kg_triples": 0,
            "free": shutil.disk_usage(root).free}
    # immutable=1: read without creating -wal/-shm files beside them
    db = sqlite3.connect(f"file:{palace_dir / 'chroma.sqlite3'}?mode=ro&immutable=1", uri=True, timeout=10)
    try:
        info["drawers"] = _not_bookkeeping_count(db)
        row = db.execute("SELECT dimension FROM collections WHERE name = ?", (COLLECTION,)).fetchone()
        info["dimension"] = row[0] if row else None
    finally:
        db.close()
    if (root / KG_FILE).is_file():
        kg = sqlite3.connect(f"file:{root / KG_FILE}?mode=ro&immutable=1", uri=True, timeout=10)
        try:
            info["kg_triples"] = kg.execute("SELECT COUNT(*) FROM triples").fetchone()[0]
        except sqlite3.Error:
            pass
        finally:
            kg.close()
    return info


# ── progress the page can read ─────────────────────────────────────────────

class Progress:
    """Thread-safe state for the progress page and the log."""

    def __init__(self):
        self._lock = threading.Lock()
        self.cancel = threading.Event()
        self.state = {"status": "running", "step": 0, "steps": list(STEPS), "done_bytes": 0,
                      "total_bytes": 0, "checked": 0, "drawers": 0, "started": time.time(),
                      "last_move": time.time(), "waiting_on": "", "message": "", "error": ""}

    def update(self, **kw):
        with self._lock:
            if "done_bytes" in kw or "checked" in kw or "step" in kw:
                kw.setdefault("last_move", time.time())
            self.state.update(kw)
        if "step" in kw:
            log.info("palace upgrade: %s", STEPS[min(kw["step"], len(STEPS) - 1)])

    def add_bytes(self, n: int, waiting_on: str = ""):
        with self._lock:
            self.state["done_bytes"] += n
            self.state["last_move"] = time.time()
            self.state["waiting_on"] = waiting_on
        if self.cancel.is_set():
            raise Cancelled("Cancelled. Your memories are exactly as they were.")

    def snapshot(self) -> dict:
        with self._lock:
            s = dict(self.state)
        elapsed = time.time() - s["started"]
        s["elapsed"] = round(elapsed, 1)
        rate = s["done_bytes"] / elapsed if elapsed > 0 else 0
        s["eta"] = (round((s["total_bytes"] - s["done_bytes"]) / rate)
                    if elapsed >= 5 and rate > 0 and s["status"] == "running" else None)
        s["stalled_for"] = round(time.time() - s["last_move"])
        return s


# ── copying and checking ───────────────────────────────────────────────────

def _sha256(path: Path, progress: Progress | None, label: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(CHUNK)
            if not block:
                break
            h.update(block)
            if progress:
                progress.add_bytes(len(block), f"checking {label}")
    return h.hexdigest()


def _copy(src: Path, dst: Path, progress: Progress | None) -> None:
    """Byte copy. The upgrade runs before anything opens these files, so a
    plain copy (SQLite's -wal/-shm included) is consistent and a restore puts
    back exactly the bytes that were there."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        while True:
            block = fi.read(CHUNK)
            if not block:
                break
            fo.write(block)
            if progress:
                progress.add_bytes(len(block), f"copying {src.name}")
    shutil.copystat(src, dst)


def _sources(palace_dir: Path) -> list[tuple[Path, str]]:
    """(file, path inside the backup) for everything the upgrade protects."""
    root = palace_dir.parent
    out = [(f, f"palace/{f.relative_to(palace_dir).as_posix()}") for f in _tree_files(palace_dir)
           if f.name != FAILED_FLAG]
    for n in (KG_FILE, KG_FILE + "-wal", KG_FILE + "-shm", CORRIDORS_FILE):
        if (root / n).is_file():
            out.append((root / n, n))
    return out


def backup(palace_dir, dest, progress: Progress | None = None) -> dict:
    """Copy the palace, KG and corridors into *dest*; write and check the manifest."""
    palace_dir, dest = Path(palace_dir), Path(dest)
    entries = {}
    sources = _sources(palace_dir)
    for src, rel in sources:
        _copy(src, dest / rel, progress)
    if progress:
        progress.update(step=2)
    for src, rel in sources:
        f = dest / rel
        digest = _sha256(f, progress, rel)
        if digest != _sha256(src, None, rel):
            raise UpgradeError(f"Backup differs from source: {rel}. Upgrade stopped.")
        entries[rel] = {"sha256": digest, "bytes": f.stat().st_size}
    manifest = {"made_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "from_marker": palace_engine.read_marker(palace_dir),
                "library_now": palace_engine.installed_version(), "files": entries}
    (dest / MANIFEST).write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return manifest


def verify_backup(dest) -> list[str]:
    """Files in the backup that do not match its manifest (empty = all good)."""
    dest = Path(dest)
    manifest = json.loads((dest / MANIFEST).read_text(encoding="utf-8"))
    bad = []
    for rel, want in manifest["files"].items():
        f = dest / rel
        if not f.is_file() or _sha256(f, None, rel) != want["sha256"]:
            bad.append(rel)
    return bad


def restore(palace_dir, dest) -> None:
    """Put the backup back. The palace as it stands is moved aside, never deleted."""
    palace_dir, dest = Path(palace_dir), Path(dest)
    bad = verify_backup(dest)
    if bad:
        raise UpgradeError(f"backup does not match its manifest: {', '.join(bad[:5])}")
    root = palace_dir.parent
    aside = dest.parent / (dest.name + "-touched")
    if aside.exists():
        aside = aside.with_name(f"{aside.name}-{time.time_ns()}")
    aside.mkdir(parents=True)
    if palace_dir.exists():
        shutil.move(str(palace_dir), str(aside / "palace"))
    side = (KG_FILE, KG_FILE + "-wal", KG_FILE + "-shm", CORRIDORS_FILE)
    for n in side:
        if (root / n).exists():
            shutil.move(str(root / n), str(aside / n))
    shutil.copytree(dest / "palace", palace_dir)
    for n in side:
        if (dest / n).is_file():
            shutil.copy2(dest / n, root / n)
    manifest = json.loads((dest / MANIFEST).read_text(encoding="utf-8"))
    for rel, want in manifest["files"].items():
        live = palace_dir / rel[len("palace/"):] if rel.startswith("palace/") else root / rel
        if _sha256(live, None, rel) != want["sha256"]:
            raise UpgradeError(f"restored {rel} does not match the backup")


# ── open with this library and check nothing is missing ────────────────────

def open_and_verify(palace_dir, expected: int, progress: Progress | None = None) -> int:
    """Open with this library (it migrates in place), count, and find one drawer."""
    os.environ.setdefault("MEMPALACE_EMBEDDING_MODEL", palace_engine.EMBEDDING_MODEL)
    from mempalace.palace import get_collection
    col = get_collection(str(palace_dir), create=False)
    db = sqlite3.connect(f"file:{Path(palace_dir) / 'chroma.sqlite3'}?mode=ro", uri=True, timeout=10)
    try:
        found = _not_bookkeeping_count(db)
    finally:
        db.close()
    if progress:
        progress.update(step=4, checked=found, drawers=expected)
    if found != expected:
        raise UpgradeError(f"{found} of {expected} memories found after opening")
    from mempalace.palace import set_palace_embedder_identity
    set_palace_embedder_identity(str(palace_dir), model=palace_engine.EMBEDDING_MODEL)
    if expected:
        got = col.get(limit=1, include=["embeddings"])
        did, emb = got["ids"][0], got["embeddings"][0]
        hit = col.query(query_embeddings=[list(emb)], n_results=1)
        if not hit["ids"] or did not in hit["ids"][0]:
            raise UpgradeError("a memory could not be found by search after opening")
    return found


# ── the whole run ──────────────────────────────────────────────────────────

def _flag(palace_dir: Path, data: dict | None) -> None:
    f = palace_dir / FAILED_FLAG
    if data is None:
        f.unlink(missing_ok=True)
    elif palace_dir.is_dir():
        f.write_text(json.dumps(data), encoding="utf-8")


def run(palace_dir, progress: Progress | None = None, now: str | None = None) -> dict:
    """Upgrade *palace_dir*. Returns the final state; never leaves it half done."""
    palace_dir = Path(palace_dir)
    progress = progress or Progress()
    stamp = now or time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    dest = palace_dir.parent / "backups" / f"pre-{palace_engine.installed_version()}-{stamp}"
    pending = palace_dir.parent / ".palace-upgrade-pending"
    backed_up = False
    try:
        progress.update(step=0)
        if pending.exists():
            record = json.loads(pending.read_text(encoding="utf-8"))
            name = record["backup"]
            original = dest.parent / name
            if (not name.startswith("pre-") or original.name != name or original.is_symlink()
                    or _sha256(original / MANIFEST, None, MANIFEST) != record["digest"]):
                raise UpgradeError("Cannot verify the interrupted upgrade backup.")
            restore(palace_dir, original)
            pending.unlink()
        if dest.exists():
            dest = dest.with_name(f"{dest.name}-{time.time_ns()}")
        _flag(palace_dir, None)
        info = inspect(palace_dir)
        progress.update(drawers=info["drawers"], total_bytes=info["bytes"] * 2)
        if info["dimension"] not in (None, MINILM_DIM):
            raise UpgradeError(f"These memories were stored with a {info['dimension']}-dimension model, "
                               f"not MiniLM ({MINILM_DIM}). Nothing was changed.")
        if info["free"] < info["bytes"] * DISK_FACTOR:
            need, have = info["bytes"] * DISK_FACTOR / 1e9, info["free"] / 1e9
            raise UpgradeError(f"Your memories need about {need:.1f} GB free to update safely, and there is "
                               f"{have:.1f} GB. Nothing was changed. Free some space and restart Aedelgard.")
        progress.update(step=1)
        backup(palace_dir, dest, progress)
        record = {"backup": dest.name, "digest": _sha256(dest / MANIFEST, None, MANIFEST)}
        tmp = pending.with_suffix(".tmp")
        tmp.write_text(json.dumps(record), encoding="utf-8")
        os.replace(tmp, pending)
        backed_up = True
        if progress.cancel.is_set():
            raise Cancelled("Cancelled. Your memories are exactly as they were.")
        progress.update(step=3)
        open_and_verify(palace_dir, info["drawers"], progress)
        if progress.cancel.is_set():
            raise Cancelled("Cancelled. Your memories are exactly as they were.")
        before = palace_engine.read_marker(palace_dir)
        palace_engine.mark(palace_dir, extra={
            "backup": str(dest), "upgraded_at": stamp,
            "from": (before or {}).get("library_version") or "overlay-era 3.8"})
        if (palace_engine.read_marker(palace_dir) or {}).get("backup") != str(dest):
            raise UpgradeError("Could not confirm the upgrade marker.")
        pending.unlink()
        backed_up = False
        progress.update(status="done", step=len(STEPS), message=(
            f"Memory updated. All {info['drawers']} memories are present. The copy made before "
            "the update is kept in Backups until you remove it."))
        log.info("palace upgrade done: %s drawers, backup %s", info["drawers"], dest)
    except Exception as e:
        log.exception("palace upgrade stopped")
        detail = str(e) if isinstance(e, UpgradeError) else f"{type(e).__name__}: {e}"
        try:
            if backed_up:
                restore(palace_dir, dest)
                pending.unlink()
        except Exception as r:
            detail += f" | restore: {r}"
            log.error("palace restore after a failed upgrade failed: %s", r)
        _flag(palace_dir, {"at": stamp, "error": detail, "backup": str(dest) if backed_up else None})
        status = "cancelled" if isinstance(e, Cancelled) else "failed"
        progress.update(status=status, error=detail, message=(
            "Recovery incomplete. Keep the original backup and retry recovery." if pending.exists() else
            str(e) if isinstance(e, UpgradeError) and not backed_up else
            "The memory update stopped, and your memories are exactly as they were. "
            "Until it works, recall uses your journal."))
    return progress.snapshot()


# ── KG repair: shown to the user, never silent ─────────────────────────────

def kg_candidates(kg_path) -> list[dict]:
    """Single-valued facts the 3.8 overlay filed as closed although they were
    the newest: valid_from empty, valid_to set, extracted after the fact that
    is open now for the same subject and predicate."""
    from .kg_single import SINGLE_VALUED_PREDICATES
    if not Path(kg_path).is_file():
        return []
    db = sqlite3.connect(f"file:{kg_path}?mode=ro", uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    marks = ",".join("?" * len(SINGLE_VALUED_PREDICATES))
    try:
        rows = db.execute(
            "SELECT w.id, w.subject, w.predicate, w.object, w.extracted_at,"
            " o.id AS open_id, o.object AS open_object, o.extracted_at AS open_extracted,"
            " COALESCE(se.name, w.subject) AS subject_name, COALESCE(we.name, w.object) AS object_name,"
            " COALESCE(oe.name, o.object) AS open_name"
            " FROM triples w JOIN triples o ON o.subject = w.subject AND o.predicate = w.predicate"
            "  AND o.valid_to IS NULL AND o.id != w.id"
            " LEFT JOIN entities se ON se.id = w.subject LEFT JOIN entities we ON we.id = w.object"
            " LEFT JOIN entities oe ON oe.id = o.object"
            f" WHERE w.predicate IN ({marks}) AND (w.valid_from IS NULL OR w.valid_from = '')"
            " AND w.valid_to IS NOT NULL AND w.object != o.object AND w.extracted_at > o.extracted_at"
            " ORDER BY w.extracted_at", tuple(SINGLE_VALUED_PREDICATES)).fetchall()
    except sqlite3.Error as e:
        log.warning("KG repair scan skipped: %s", e)
        return []
    finally:
        db.close()
    return [dict(r) for r in rows]


def kg_apply(kg, kg_path, ids: list[str], ledger_dir) -> list[dict]:
    """Make each approved candidate current with KnowledgeGraph.supersede();
    every change goes to the ledger so it can be undone."""
    done = []
    wanted = {c["id"]: c for c in kg_candidates(kg_path)}
    ledger = Path(ledger_dir) / LEDGER
    ledger.parent.mkdir(parents=True, exist_ok=True)
    for i in ids:
        c = wanted.get(i)
        if not c:
            continue
        new_id = kg.supersede(c["subject_name"], c["predicate"], c["open_name"], c["object_name"])
        entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "repaired": i,
                 "closed": c["open_id"], "opened": new_id, "subject": c["subject_name"],
                 "predicate": c["predicate"], "was": c["open_name"], "now": c["object_name"]}
        with open(ledger, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        done.append(entry)
    return done


def kg_undo(kg_path, ledger_dir) -> int:
    """Reverse every change in the ledger, newest first."""
    ledger = Path(ledger_dir) / LEDGER
    if not ledger.is_file():
        return 0
    entries = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines() if line.strip()]
    db = sqlite3.connect(str(kg_path), timeout=10)
    try:
        with db:
            for e in reversed(entries):
                db.execute("DELETE FROM triples WHERE id = ?", (e["opened"],))
                db.execute("UPDATE triples SET valid_to = NULL WHERE id = ?", (e["closed"],))
    finally:
        db.close()
    ledger.rename(ledger.with_suffix(f".undone-{int(time.time())}.jsonl"))
    return len(entries)


def backups(data_root) -> list[dict]:
    """Pre-upgrade backups with their age, for the 30-day reminder."""
    out = []
    for d in sorted((Path(data_root) / "backups").glob("pre-*")):
        if (d / MANIFEST).is_file():
            out.append({"path": str(d), "age_days": round((time.time() - d.stat().st_mtime) / 86400, 1)})
    return out
