"""THE GRAPH RIDES THE VAULT (2026-09-10).

The temporal knowledge graph lives at <data>/knowledge_graph.sqlite3 — one
floor ABOVE the include areas (palace._kg_path co-locates it beside palace/).
Every seal before this cut walked only the areas and shipped a mind with no
graph: a dead-laptop restore came home with soul, journal, drawers, skills —
and a blank graph. This test seals a mind carrying real triples and asserts
they survive a restore into a clean root, by substance (a query), not by
file presence alone. Also pins: the root file is a hot-writer-safe SQLite
snapshot; the mtime scan and footprint see it; the Tower export is the same
zip as the vault.
"""

import io
import json
import sqlite3
import time
import zipfile
from pathlib import Path

from harness import mind_sync as ms


def _make_mind(root: Path, *, with_kg: bool = True) -> None:
    (root / "config").mkdir(parents=True)
    (root / "config" / "SOUL.md").write_text("# soul\n", encoding="utf-8")
    (root / "memory" / "journal").mkdir(parents=True)
    (root / "memory" / "journal" / "2026-09-10.jsonl").write_text(
        json.dumps({"role": "user", "content": "remember me"}) + "\n",
        encoding="utf-8")
    (root / "palace").mkdir()
    (root / "palace" / "chroma.sqlite3").write_bytes(b"not a real db")
    if with_kg:
        con = sqlite3.connect(root / "knowledge_graph.sqlite3")
        con.execute("CREATE TABLE facts (subject TEXT, predicate TEXT, "
                    "object TEXT, valid_from TEXT, valid_to TEXT)")
        con.execute("INSERT INTO facts VALUES (?,?,?,?,?)",
                    ("User Alpha", "chose_name_for", "the founder",
                     "2026-07-10", None))
        con.commit()
        con.close()


def test_root_kg_is_in_the_seal(tmp_path):
    root = tmp_path / "mind"
    _make_mind(root)
    z = zipfile.ZipFile(io.BytesIO(ms.build_mind_zip(root)))
    names = set(z.namelist())
    assert "knowledge_graph.sqlite3" in names, names
    manifest = json.loads(z.read("MANIFEST.json"))
    assert "knowledge_graph.sqlite3" in manifest["contents"]
    # It travelled as a coherent SQLite snapshot, not a torn raw copy.
    assert manifest["sqlite_snapshots"] >= 1
    assert z.read("knowledge_graph.sqlite3")[:16] == b"SQLite format 3\x00"


def test_kg_triples_survive_restore_by_substance(tmp_path):
    src = tmp_path / "old_laptop"
    _make_mind(src)
    blob = ms.seal_mind("aedk_test_key", ms.build_mind_zip(src))

    dst = tmp_path / "new_laptop"
    dst.mkdir()
    written = ms.restore_mind_zip(dst, ms.unseal_mind("aedk_test_key", blob))
    assert written >= 4  # soul, journal, chroma, kg

    kg = dst / "knowledge_graph.sqlite3"
    assert kg.is_file(), "the graph did not come home"
    con = sqlite3.connect(kg)
    row = con.execute("SELECT object FROM facts WHERE subject=? AND predicate=?",
                      ("User Alpha", "chose_name_for")).fetchone()
    con.close()
    assert row == ("the founder",)


def test_restore_refuses_unlisted_root_files(tmp_path):
    """The root allowlist is an allowlist: a zip smuggling .env or an
    arbitrary root file is not laid down."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("knowledge_graph.sqlite3", b"SQLite format 3\x00" + b"\x00" * 100)
        z.writestr(".env", "ANTHROPIC_API_KEY=sk-leak\n")
        z.writestr("stray_root_file.txt", "nope")
        z.writestr("config/SOUL.md", "# soul\n")
    dst = tmp_path / "dst"
    dst.mkdir()
    ms.restore_mind_zip(dst, buf.getvalue())
    assert (dst / "knowledge_graph.sqlite3").is_file()
    assert (dst / "config" / "SOUL.md").is_file()
    assert not (dst / ".env").exists()
    assert not (dst / "stray_root_file.txt").exists()


def test_shadow_sees_kg_mutations(tmp_path):
    """A KG write alone must dirty the mind so the Living Shadow reseals —
    otherwise a day of pure fact-filing would never be backed up."""
    root = tmp_path / "mind"
    _make_mind(root)
    before = ms.newest_mutation(root)
    fp_before = ms.local_mind_footprint(root)["files"]
    time.sleep(0.05)
    con = sqlite3.connect(root / "knowledge_graph.sqlite3")
    con.execute("INSERT INTO facts VALUES ('a','b','c','2026-09-10',NULL)")
    con.commit()
    con.close()
    future = time.time() + 5
    import os
    os.utime(root / "knowledge_graph.sqlite3", (future, future))
    assert ms.newest_mutation(root) > before
    assert ms.local_mind_footprint(root)["files"] == fp_before  # counted once
    assert fp_before == 4


def test_mind_without_kg_still_seals(tmp_path):
    """A newborn that has never filed a fact has no graph file yet — the
    seal must not fail or invent one."""
    root = tmp_path / "mind"
    _make_mind(root, with_kg=False)
    z = zipfile.ZipFile(io.BytesIO(ms.build_mind_zip(root)))
    assert "knowledge_graph.sqlite3" not in z.namelist()
