"""One door to chroma.sqlite3 (harness/palace_io.py).

THE WOUND (2026-11-30, live body.log, "LOOP STALL ... 1089.9s"): a Chroma call
that has to wait for a SQLite lock on chroma.sqlite3 does not release the GIL
while it waits. When the lock is held by a plain ``sqlite3`` read in ANOTHER
THREAD OF THE SAME PROCESS (that day: ``/api/palace-stats``), that thread needs
the GIL to finish its read, and the two wait on each other: every Python thread
in the body stops, the loop watchdog included.

THE RULE these tests guard: every thread that touches chroma.sqlite3, through
Chroma or through plain ``sqlite3``, holds ``palace_io.LOCK`` while it does.
A thread waiting for a ``threading`` lock releases the GIL, so the wait is
ordinary and nothing freezes.
"""
from __future__ import annotations

import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DIM = 8


def _vec(i: int) -> list[float]:
    return [float((i * 7 + k) % 5) + 0.5 for k in range(DIM)]


def _build_palace(palace: Path, n: int = 12):
    """A small real palace with explicit vectors (no embedding model needed)."""
    from mempalace.backends.chroma import ChromaBackend
    palace.mkdir(parents=True, exist_ok=True)
    backend = ChromaBackend()
    col = backend.get_collection(str(palace), "mempalace_drawers", create=True)
    ids = [f"drawer_{i:03d}" for i in range(n)]
    col.add(documents=[f"seal ledger drawer {i}" for i in range(n)], ids=ids,
            embeddings=[_vec(i) for i in range(n)],
            metadatas=[{"wing": "agent", "room": "general", "hall": "h",
                        "source_file": f"f{i}.md", "added_by": "test"} for i in range(n)])
    return backend, col


@pytest.fixture
def palace(tmp_path, monkeypatch):
    from harness import palace as hp  # importing it installs the Chroma chokepoint
    assert hp is not None
    p = tmp_path / "mind" / "palace"
    monkeypatch.setenv("MEMPALACE_PATH", str(p))
    backend, col = _build_palace(p)
    yield p, col
    backend.close()


def _waits_for_the_lock(fn) -> bool:
    """True when *fn*, run in a thread, does not finish while another thread
    holds the palace lock, and does finish once that thread lets go."""
    from harness import palace_io
    held, release, done = threading.Event(), threading.Event(), threading.Event()
    errors: list[BaseException] = []

    def holder():
        with palace_io.LOCK:
            held.set()
            release.wait(10)

    def worker():
        try:
            fn()
        except BaseException as e:  # noqa: BLE001 - reported below
            errors.append(e)
        finally:
            done.set()

    h = threading.Thread(target=holder, daemon=True)
    h.start()
    assert held.wait(5)
    w = threading.Thread(target=worker, daemon=True)
    w.start()
    finished_early = done.wait(0.4)
    release.set()
    h.join(5)
    assert done.wait(20), "the call never finished after the lock was released"
    assert not errors, f"the call raised: {errors[0]!r}"
    return not finished_early


def test_every_chroma_call_goes_through_the_palace_lock(palace):
    _, col = palace
    assert _waits_for_the_lock(col.count), "a Chroma read ran without the palace lock"
    assert _waits_for_the_lock(
        lambda: col.add(documents=["x"], ids=["drawer_new"], embeddings=[_vec(99)],
                        metadatas=[{"wing": "agent", "room": "general"}])
    ), "a Chroma write ran without the palace lock"


def test_opening_a_palace_goes_through_the_palace_lock(palace):
    p, _ = palace
    from mempalace.backends.chroma import ChromaBackend

    def reopen():
        b = ChromaBackend()
        try:
            b.get_collection(str(p), "mempalace_drawers").count()
        finally:
            b.close()

    from harness import palace as hp
    hp._refresh_chroma_view()  # drop the cached system, so this is a real open
    assert _waits_for_the_lock(reopen)


def test_mempalace_rebuilds_its_client_under_the_palace_lock(palace, monkeypatch):
    p, _ = palace
    from harness import palace as hp, palace_io
    from mempalace.backends.chroma import ChromaBackend
    owned = []
    real = ChromaBackend._prepare_palace_for_open
    monkeypatch.setattr(ChromaBackend, "_prepare_palace_for_open", staticmethod(
        lambda path: owned.append(palace_io.LOCK._is_owned()) or real(path)))
    hp._refresh_chroma_view()
    assert hp._drawers_collection().count() >= 12
    assert owned and all(owned), "the pre-open safety pass ran without the palace lock"


def _readers(p: Path):
    from harness import mind_sync, palace as hp, palace_hnsw_guard as hg
    from harness import palace_map, readiness, workspace_live
    db = p / "chroma.sqlite3"
    root = p.parent

    def walk_the_map():
        with palace_map._ro(db) as con:
            con.execute("SELECT COUNT(*) FROM embeddings").fetchone()

    return {
        "palace.drawer_count": hp.drawer_count,
        "palace._scoped_sqlite_search": lambda: hp._scoped_sqlite_search(
            str(p), "seal ledger", 5, None, None, None, None, True),
        "readiness._probe_palace_readable": lambda: readiness._probe_palace_readable(p),
        "hnsw_guard.find_unindexed_hnsw_orphans": lambda: hg.find_unindexed_hnsw_orphans(str(p)),
        "hnsw_guard.flush_palace_hnsw_if_needed": lambda: hg.flush_palace_hnsw_if_needed(str(p)),
        "palace_map._ro": walk_the_map,
        "mind_sync._palace_has_agent_drawers": lambda: mind_sync._palace_has_agent_drawers(root),
        "mind_sync._sqlite_snapshot_bytes": lambda: mind_sync._sqlite_snapshot_bytes(db),
        "workspace_live._build_context_cards": lambda: workspace_live._build_context_cards(
            root / "corridors.json", root),
    }


READER_NAMES = [
    "palace.drawer_count", "palace._scoped_sqlite_search",
    "readiness._probe_palace_readable", "hnsw_guard.find_unindexed_hnsw_orphans",
    "hnsw_guard.flush_palace_hnsw_if_needed", "palace_map._ro",
    "mind_sync._palace_has_agent_drawers", "mind_sync._sqlite_snapshot_bytes",
    "workspace_live._build_context_cards",
]


@pytest.mark.parametrize("name", READER_NAMES)
def test_plain_sqlite_readers_take_the_palace_lock(palace, name):
    p, _ = palace
    assert _waits_for_the_lock(_readers(p)[name]), (
        f"{name} read chroma.sqlite3 without the palace lock")


def test_palace_stats_route_takes_the_palace_lock(palace):
    from flask import Flask
    from tower.app_palace import register_palace_stats
    app = Flask(__name__)
    register_palace_stats(app)
    client = app.test_client()
    assert _waits_for_the_lock(lambda: client.get("/api/palace-stats"))
    assert client.get("/api/palace-stats").get_json()["drawers"] >= 12


def test_library_reads_are_made_under_the_palace_lock(palace, monkeypatch):
    """mempalace opens its own plain sqlite3 connections (the index health
    verdict, the searcher's lexical pass). The body calls them under the lock."""
    from harness import palace as hp, palace_io

    seen: dict[str, bool] = {}

    def spy(name, result):
        def fn(*a, **k):
            seen[name] = palace_io.LOCK._is_owned()
            return result
        return fn

    import mempalace.backends.chroma as mc
    import mempalace.searcher as ms
    monkeypatch.setattr(mc, "hnsw_capacity_status",
                        spy("hnsw_capacity_status", {"status": "diverged", "diverged": True}))
    monkeypatch.setattr(ms, "search_memories", spy("search_memories", {"results": []}))
    hp.search("seal ledger", hall="h")
    hp.search("seal ledger")
    assert seen == {"hnsw_capacity_status": True, "search_memories": True}


_HAZARD = r"""
import sqlite3, sys, threading, time
sys.path.insert(0, sys.argv[2])
from harness import palace as hp, palace_io
from mempalace.backends.chroma import ChromaBackend

palace = sys.argv[1]
col = ChromaBackend().get_collection(palace, "mempalace_drawers")
col.count()
reading = threading.Event()


def reader():  # what /api/palace-stats does: a plain read in another thread
    with palace_io.LOCK:
        con = sqlite3.connect(f"file:{palace}/chroma.sqlite3?mode=ro", uri=True)
        cur = con.execute("SELECT id FROM embeddings")
        cur.fetchone()
        reading.set()
        time.sleep(1.0)        # the read is still open: a SHARED lock is held
        cur.close(); con.close()


r = threading.Thread(target=reader); r.start(); reading.wait()
col.add(documents=["x"], ids=["drawer_hazard"], embeddings=[[0.5] * 8],
        metadatas=[{"wing": "agent", "room": "general"}])
r.join()
print("SURVIVED", col.count())
"""


def test_a_chroma_write_survives_a_plain_reader_in_another_thread(palace):
    """The live deadlock, end to end. Run in a child process on purpose: when
    this regresses the child freezes with the GIL held, and only a process
    boundary lets the test fail instead of hanging the whole suite."""
    p, _ = palace
    try:
        out = subprocess.run([sys.executable, "-c", _HAZARD, p.as_posix(), str(ROOT)],
                             capture_output=True, text=True, timeout=90)
    except subprocess.TimeoutExpired:
        pytest.fail("deadlock: a Chroma write and a plain sqlite reader froze the process")
    assert "SURVIVED 13" in out.stdout, out.stderr[-800:]


def test_first_run_hint_stops_counting_drawers_once_the_palace_has_five(tmp_path, monkeypatch):
    """`drawer_count()` ran on the event loop for every prompt build. A palace
    never goes back to first-run, so the count stops once it has reached five."""
    from harness import palace as hp
    from harness.memory import MemoryManager
    (tmp_path / "config").mkdir()
    (tmp_path / "memory").mkdir()
    mm = MemoryManager(str(tmp_path / "config"), str(tmp_path / "memory"))
    calls = []
    monkeypatch.setattr(hp, "drawer_count", lambda: calls.append(1) or 2)
    mm.build_dynamic_text()
    mm.build_dynamic_text()
    assert len(calls) == 2, "a nearly empty palace is still counted on every build"
    monkeypatch.setattr(hp, "drawer_count", lambda: calls.append(1) or 9)
    mm.build_dynamic_text()
    mm.build_dynamic_text()
    mm.build_dynamic_text()
    assert len(calls) == 3, "the count must stop once the palace is past first-run"
