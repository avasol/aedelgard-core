"""The startup upgrade of an overlay-era palace (harness/palace_upgrade.py).

Fixture: a palace with no engine marker (as every 3.8 body wrote), drawers in
several lifecycle states and corridors, a KG with a name the 3.8 overlay filed
as closed, and corridors.json. The upgrade must back it up, verify, mark it;
on any failure put it back exactly and keep it closed.
"""
import json
import subprocess
import sys
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import chromadb
import pytest

from harness import palace_engine, palace_upgrade as pu, palace_upgrade_page as page

N = 40


_BUILD = r"""
import json, random, sqlite3, sys
from pathlib import Path
import chromadb
from mempalace.knowledge_graph import KnowledgeGraph
root, n, dim = Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
col = chromadb.PersistentClient(path=str(root / "palace")).get_or_create_collection("mempalace_drawers")
rnd = random.Random(7)
states = ["active", "superseded", "retired", "active"]
col.add(ids=[f"d{i}" for i in range(n)],
        documents=[f"memory number {i} about the northern ridge" for i in range(n)],
        metadatas=[{"wing": "w", "room": f"r{i % 3}", "lifecycle_status": states[i % 4],
                    "corridor": "migration" if i % 2 else "", "origin": "agent"} for i in range(n)],
        embeddings=[[rnd.random() for _ in range(dim)] for _ in range(n)])
kg = KnowledgeGraph(db_path=str(root / "knowledge_graph.sqlite3"))
kg.add_triple("mind", "named_self", "Jaina", valid_from="2026-03-01")
kg.add_triple("mind", "named_self", "Ellie", valid_to="2026-03-01")   # the overlay's bug
kg.close() if hasattr(kg, "close") else None
db = sqlite3.connect(str(root / "knowledge_graph.sqlite3"))
with db:
    db.execute("UPDATE triples SET extracted_at='2026-03-01 10:00:00' WHERE object LIKE '%jaina%'")
    db.execute("UPDATE triples SET extracted_at='2026-03-12 10:00:00', valid_from=NULL WHERE object LIKE '%ellie%'")
db.close()
(root / "corridors.json").write_text(json.dumps([{"name": "migration", "slug": "migration"}]))
"""


def _overlay_era(root: Path, n=N, dim=384) -> Path:
    """Built in its own process, as a body before this one would have: the
    test process must not hold a Chroma client on the palace beforehand."""
    subprocess.run([sys.executable, "-c", _BUILD, str(root), str(n), str(dim)], check=True, timeout=120)
    return root / "palace"


def _hashes(root: Path) -> dict:
    out = {}
    for f in sorted(root.rglob("*")):
        if f.is_file() and "backups" not in f.parts:
            out[f.relative_to(root).as_posix()] = f.read_bytes()
    return out


@pytest.fixture
def palace(tmp_path):
    return _overlay_era(tmp_path)


def test_needs_upgrade(tmp_path, palace):
    assert pu.needs_upgrade(palace)
    assert not pu.needs_upgrade(tmp_path / "empty")
    palace_engine.mark(palace)
    assert not pu.needs_upgrade(palace)


def test_inspect_counts(palace):
    info = pu.inspect(palace)
    assert info["drawers"] == N and info["dimension"] == 384 and info["kg_triples"] == 2


def test_upgrade_backs_up_verifies_and_marks(tmp_path, palace):
    before = _hashes(tmp_path)
    s = pu.run(palace, now="t1")
    assert s["status"] == "done", s
    assert f"All {N} memories are present" in s["message"]
    m = palace_engine.read_marker(palace)
    assert m["library_version"] == palace_engine.installed_version()
    assert m["embedding_model"] == "minilm" and m["from"] == "overlay-era 3.8"
    dest = Path(m["backup"])
    assert dest.name.endswith("-t1") and pu.verify_backup(dest) == []
    manifest = json.loads((dest / pu.MANIFEST).read_text())
    assert {"knowledge_graph.sqlite3", "corridors.json", "palace/chroma.sqlite3"} <= set(manifest["files"])
    copied = {k: (dest / k).read_bytes() for k in before if not k.endswith(".sqlite3")}
    assert all(copied[k] == before[k] for k in copied)
    assert not (palace / pu.FAILED_FLAG).exists() and not pu.needs_upgrade(palace)
    palace_engine.check(palace)   # opens


def test_lifecycle_and_corridor_stamps_survive(tmp_path, palace):
    assert pu.run(palace)["status"] == "done"
    col = chromadb.PersistentClient(path=str(palace)).get_collection(pu.COLLECTION)
    metas = col.get(include=["metadatas"])["metadatas"]
    assert sum(m["lifecycle_status"] == "retired" for m in metas) == N // 4
    assert sum(m["corridor"] == "migration" for m in metas) == N // 2


def test_not_enough_disk_changes_nothing_and_keeps_closed(tmp_path, palace, monkeypatch):
    before = _hashes(tmp_path)
    monkeypatch.setattr(pu.shutil, "disk_usage", lambda p: type("U", (), {"free": 10})())
    s = pu.run(palace)
    assert s["status"] == "failed" and "GB free" in s["message"]
    assert _hashes(tmp_path) == {**before, "palace/" + pu.FAILED_FLAG: (palace / pu.FAILED_FLAG).read_bytes()}
    assert not (tmp_path / "backups").exists()
    with pytest.raises(palace_engine.PalaceClosed):
        palace_engine.check(palace)


def test_wrong_embedder_stops(tmp_path):
    palace = _overlay_era(tmp_path, n=5, dim=768)
    s = pu.run(palace)
    assert s["status"] == "failed" and "768-dimension" in s["message"]


def test_failed_verify_puts_the_backup_back(tmp_path, palace, monkeypatch):
    before = _hashes(tmp_path)

    def broken(palace_dir, expected, progress=None):
        (Path(palace_dir) / "chroma.sqlite3").write_bytes(b"ruined")
        raise pu.UpgradeError("3 of 40 memories found after opening")
    monkeypatch.setattr(pu, "open_and_verify", broken)
    s = pu.run(palace, now="t2")
    assert s["status"] == "failed" and "exactly as they were" in s["message"]
    after = _hashes(tmp_path)
    after.pop("palace/" + pu.FAILED_FLAG)
    assert after == before
    touched = tmp_path / "backups" / f"pre-{palace_engine.installed_version()}-t2-touched"
    assert (touched / "palace" / "chroma.sqlite3").read_bytes() == b"ruined"   # kept, not deleted
    assert palace_engine.read_marker(palace) is None
    with pytest.raises(palace_engine.PalaceClosed):
        palace_engine.check(palace)
    monkeypatch.undo()
    assert pu.run(palace)["status"] == "done"            # try again clears it
    palace_engine.check(palace)


def test_cancel_changes_nothing(tmp_path, palace):
    before = _hashes(tmp_path)
    prog = pu.Progress()
    prog.cancel.set()
    s = pu.run(palace, prog)
    assert s["status"] == "cancelled"
    after = _hashes(tmp_path)
    after.pop("palace/" + pu.FAILED_FLAG)
    assert after == before


def test_existing_palace_is_not_marked_by_a_plain_open(palace):
    from harness import palace_io
    palace_io.install_chroma_lock()
    from mempalace.backends.chroma import ChromaBackend
    ChromaBackend._prepare_palace_for_open(str(palace))
    assert palace_engine.read_marker(palace) is None and pu.needs_upgrade(palace)


def test_kg_repair_lists_applies_and_undoes(tmp_path, palace):
    kg_path = tmp_path / pu.KG_FILE
    cands = pu.kg_candidates(kg_path)
    assert [(c["object_name"], c["open_name"]) for c in cands] == [("Ellie", "Jaina")]
    from mempalace.knowledge_graph import KnowledgeGraph
    kg = KnowledgeGraph(db_path=str(kg_path))
    done = pu.kg_apply(kg, kg_path, [cands[0]["id"]], tmp_path / "ledger")
    assert done[0]["now"] == "Ellie"
    current = [r for r in kg.query_entity("mind") if r["current"]]
    assert [r["object"] for r in current] == ["Ellie"]
    assert pu.kg_candidates(kg_path) == []
    assert pu.kg_undo(kg_path, tmp_path / "ledger") == 1
    current = [r for r in KnowledgeGraph(db_path=str(kg_path)).query_entity("mind") if r["current"]]
    assert [r["object"] for r in current] == ["Jaina"]


def test_progress_page_serves_state_and_cancel(palace):
    session = page._Session(palace)
    server = ThreadingHTTPServer(("127.0.0.1", 0), page._handler(session))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        assert json.load(urllib.request.urlopen(base + "/healthz"))["status"] == "upgrading"
        s = json.load(urllib.request.urlopen(base + "/upgrade/progress"))
        assert s["steps"] == list(pu.STEPS) and s["eta"] is None
        assert b"Updating how your memories are stored" in urllib.request.urlopen(base + "/chat").read()
        urllib.request.urlopen(urllib.request.Request(base + "/upgrade/cancel", method="POST", data=b""))
        assert session.progress.cancel.is_set()
    finally:
        server.shutdown()
        server.server_close()


def test_run_if_needed_upgrades_headless(palace, monkeypatch):
    monkeypatch.setenv("AEDELGARD_HEADLESS", "1")
    s = page.run_if_needed(palace, "127.0.0.1", 0)
    assert s["status"] == "done"
    assert page.run_if_needed(palace, "127.0.0.1", 0) is None   # nothing left to do


def test_tower_kg_card_routes(tmp_path, palace, monkeypatch):
    from flask import Flask
    from tower.palace_upgrade_routes import register_palace_upgrade
    monkeypatch.setenv("MEMPALACE_PATH", str(palace))
    app = Flask(__name__)
    register_palace_upgrade(app, tmp_path)
    c = app.test_client()
    state = c.get("/api/palace/upgrade").get_json()
    assert len(state["kg_candidates"]) == 1 and state["failed"] is None
    r = c.post("/api/palace/kg-repair", json={"ids": [state["kg_candidates"][0]["id"]]}).get_json()
    assert r["repaired"][0]["now"] == "Ellie"
    assert c.get("/api/palace/upgrade").get_json()["kg_candidates"] == []
    assert c.post("/api/palace/kg-repair/undo").get_json()["undone"] == 1
    ids = [x["id"] for x in c.get("/api/palace/upgrade").get_json()["kg_candidates"]]
    c.post("/api/palace/kg-repair/dismiss", json={"ids": ids})
    assert c.get("/api/palace/upgrade").get_json()["kg_candidates"] == []


def test_card_script_writes_text_only():
    js = (Path(__file__).resolve().parents[1] / "tower" / "static" / "signal-palace-upgrade.js").read_text()
    assert "innerHTML" not in js and "/api/palace/upgrade" in js


def test_restart_preserves_original_rollback(palace, monkeypatch):
    side = palace.parent / 'corridors.json'
    original = side.read_bytes()

    def interrupted(*args):
        side.write_bytes(b'[]')
        raise SystemExit(91)

    monkeypatch.setattr(pu, 'open_and_verify', interrupted)
    with pytest.raises(SystemExit):
        pu.run(palace, now='first')
    first = next((palace.parent / 'backups').glob('pre-*-first'))
    assert pu.verify_backup(first) == [] and (first / side.name).read_bytes() == original
    monkeypatch.setattr(pu, 'open_and_verify', lambda *args: None)
    assert pu.run(palace, now='retry')['status'] == 'done'
    chosen = Path(palace_engine.read_marker(palace)['backup'])
    assert pu.verify_backup(chosen) == []
    pu.restore(palace, chosen)
    assert side.read_bytes() == original


def test_wrong_copy_blocks_conversion(palace, monkeypatch):
    copy = pu._copy
    opened = []

    def faulty(src, dst, progress):
        copy(src, dst, progress)
        if dst.name == 'corridors.json':
            dst.write_bytes(b'x' * dst.stat().st_size)

    monkeypatch.setattr(pu, '_copy', faulty)
    monkeypatch.setattr(pu, 'open_and_verify', lambda *args: opened.append(True))
    side = palace.parent / 'corridors.json'
    before = side.read_bytes()
    result = pu.run(palace)
    assert not opened and result['status'] == 'failed'
    assert side.read_bytes() == before
    assert not palace_engine.read_marker(palace)


def test_invalid_pending_digest_blocks_retry(palace, monkeypatch):
    pending = palace.parent / '.palace-upgrade-pending'
    monkeypatch.setattr(pu, 'open_and_verify', lambda *args: sys.exit(91))
    with pytest.raises(SystemExit):
        pu.run(palace)
    record = json.loads(pending.read_text())
    record['digest'] = '0' * 64
    pending.write_text(json.dumps(record))
    assert pu.run(palace)['status'] == 'failed'
    assert json.loads(pending.read_text()) == record
