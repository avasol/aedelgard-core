"""The fast draw must actually draw.

Wound (2026-11-02): `harness/palace.py::add_drawer`'s fast in-process path called
`mempalace.miner.add_drawer(..., origin=..., confidence=..., session_id=...)`. The
mempalace bundled inside the frozen body ships the STOCK signature, which rejects
those kwargs. `_fast_embed()` therefore raised `TypeError` on every single call, the
exception was swallowed at DEBUG level, and every ordinary drawer filing fell through
to the full `mempalace mine` — which costs 118-275 s against the palace's 115,916
drawers and died at the 90 s `MINE_TIMEOUT_SEC` wall. The drawer was committed by the
miner and then the mine was killed; the batch was queued and eventually quarantined.

Offline and deterministic: fake mempalace modules, tmp archive root, no palace, no
embedding model, no network. The FULL MINE IS FORBIDDEN in these tests — a fake whose
`mine()` explodes if called proves the fast path is genuinely taken.
"""
import asyncio
import logging
import sys
import types
from pathlib import Path

import pytest

from harness import palace


# ── fakes ─────────────────────────────────────────────────────────────────────

class FakeCollection:
    """Minimal chromadb-shaped collection: upsert/get/update, metadata in memory."""

    def __init__(self):
        self.rows = {}          # id -> metadata dict
        self.documents = {}     # id -> content str
        self.upsert_calls = 0
        self.update_calls = 0

    def upsert(self, documents, ids, metadatas):
        self.upsert_calls += 1
        for i, doc, meta in zip(ids, documents, metadatas):
            self.rows[i] = dict(meta)
            self.documents[i] = doc

    def update(self, ids, metadatas):
        self.update_calls += 1
        for i, meta in zip(ids, metadatas):
            self.rows[i] = dict(meta)

    def get(self, ids=None, where=None, include=None, limit=None):
        if ids is not None:
            got = [i for i in ids if i in self.rows]
            return {"ids": got, "metadatas": [self.rows[i] for i in got]}
        if where and "source_file" in where:
            want = where["source_file"]
            hits = [i for i, m in self.rows.items() if m.get("source_file") == want]
            if limit:
                hits = hits[:limit]
            return {"ids": hits, "metadatas": [self.rows[i] for i in hits]}
        return {"ids": list(self.rows), "metadatas": list(self.rows.values())}


def _install_fake_mempalace(monkeypatch, *, supports_lm: bool, collection=None,
                            record=None, explode_on_mine=True):
    """Install fake `mempalace.miner` / `mempalace.palace` modules.

    `supports_lm` selects which library generation is simulated:
      True  -> dev/venv copy carrying the Living-Memory extension (origin/... kwargs)
      False -> the frozen body's STOCK copy (the wound)

    `record`, if given, receives the kwargs each add_drawer call was made with.
    """
    col = collection or FakeCollection()
    calls = record if record is not None else []

    def add_drawer(collection, wing, room, content, source_file, chunk_index, agent,
                   lifecycle_status="active", confidence=1.0, origin="unknown",
                   session_id=None, superseded_by=None):
        kwargs = dict(wing=wing, room=room, content=content, source_file=source_file,
                      chunk_index=chunk_index, agent=agent, origin=origin,
                      confidence=confidence, session_id=session_id)
        calls.append(kwargs)
        collection.upsert(documents=[content], ids=[_fake_id(wing, room, source_file, chunk_index)],
                          metadatas=[{"wing": wing, "room": room, "source_file": source_file,
                                      "chunk_index": chunk_index, "agent": agent}])
        return True

    if not supports_lm:
        # The STOCK signature: rejects origin/confidence/session_id.
        def add_drawer_stock(collection, wing, room, content, source_file, chunk_index, agent):
            calls.append(dict(wing=wing, room=room, content=content, source_file=source_file,
                              chunk_index=chunk_index, agent=agent))
            collection.upsert(documents=[content],
                              ids=[_fake_id(wing, room, source_file, chunk_index)],
                              metadatas=[{"wing": wing, "room": room, "source_file": source_file,
                                          "chunk_index": chunk_index, "agent": agent}])
            return True
        add_drawer = add_drawer_stock

    def mine(*a, **k):
        if explode_on_mine:
            raise AssertionError("FULL MINE MUST NOT RUN — the fast path failed")
        return 0

    miner_mod = types.ModuleType("mempalace.miner")
    miner_mod.add_drawer = add_drawer
    miner_mod.mine = mine

    ids_mod = types.ModuleType("mempalace.ids")
    ids_mod.make_drawer_id_from_chunk = _fake_id

    palace_mod = types.ModuleType("mempalace.palace")
    palace_mod.get_collection = lambda path: col

    pkg = types.ModuleType("mempalace")
    pkg.__path__ = []                      # make it a package: mempalace.backends.*
    pkg.miner = miner_mod
    pkg.ids = ids_mod
    pkg.palace = palace_mod

    backends_mod = types.ModuleType("mempalace.backends")
    backends_mod.__path__ = []

    class FakeChromaBackend:
        def __init__(self, *a, **k):
            self._clients = {}
            self._freshness = {}
        @classmethod
        def for_path(cls, *a, **k):
            return cls()
        def get_collection(self, *a, **k):
            return col

    chroma_mod = types.ModuleType("mempalace.backends.chroma")
    chroma_mod.ChromaBackend = FakeChromaBackend
    backends_mod.chroma = chroma_mod

    for name, mod in (("mempalace", pkg),
                      ("mempalace.miner", miner_mod),
                      ("mempalace.ids", ids_mod),
                      ("mempalace.palace", palace_mod),
                      ("mempalace.backends", backends_mod),
                      ("mempalace.backends.chroma", chroma_mod)):
        monkeypatch.setitem(sys.modules, name, mod)

    # _drawers_collection() opens the collection directly; point it at the fake.
    monkeypatch.setattr(palace, "_drawers_collection", lambda: col, raising=False)
    # No chroma/hnsw cache to refresh in a fake; keep the contract, not the machinery.
    monkeypatch.setattr(palace, "_refresh_chroma_view", lambda: None, raising=False)
    async def _noop_refresh(*a, **k):
        return None
    monkeypatch.setattr(palace, "refresh_wake_up_cache", _noop_refresh, raising=False)
    return col, calls


def _fake_id(wing, room, source_file, chunk_index):
    return f"{wing}|{room}|{source_file}|{chunk_index}"


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# ── the wound ─────────────────────────────────────────────────────────────────

def test_stock_library_still_files_without_the_full_mine(monkeypatch, tmp_path):
    """The wound, directly: bundled mempalace has the stock signature.

    Filing must still succeed, and the full mine (which costs minutes) must never
    be reached.
    """
    monkeypatch.setattr(palace, "_archive_root", lambda: tmp_path)
    col, calls = _install_fake_mempalace(monkeypatch, supports_lm=False)

    out = _run(palace.add_drawer("a fact worth keeping", topic="probe", room="harness",
                                 origin="decision", confidence=0.9))

    assert col.upsert_calls == 1, "the drawer was never written"
    assert len(calls) == 1, "the fast path did not make exactly one library call"
    assert "Filed to palace" in out, out


def test_stock_library_records_living_memory_metadata(monkeypatch, tmp_path):
    """origin/confidence/session must survive even when the library cannot take them
    as kwargs — augmented in place, never dropped."""
    monkeypatch.setattr(palace, "_archive_root", lambda: tmp_path)
    col, _ = _install_fake_mempalace(monkeypatch, supports_lm=False)

    _run(palace.add_drawer("the correction", topic="wound", room="harness",
                           origin="correction", confidence=0.75, session_id="S-42"))

    assert col.rows, "nothing was written"
    meta = next(iter(col.rows.values()))
    assert meta.get("origin") == "correction", meta
    assert float(meta.get("confidence")) == 0.75, meta
    assert meta.get("session_id") == "S-42", meta


def test_modern_library_receives_kwargs_natively(monkeypatch, tmp_path):
    """When the library DOES support the extension, pass it through natively —
    no silent double-write, no downgrade."""
    monkeypatch.setattr(palace, "_archive_root", lambda: tmp_path)
    col, calls = _install_fake_mempalace(monkeypatch, supports_lm=True)

    _run(palace.add_drawer("modern path", topic="probe", room="harness",
                           origin="milestone", confidence=0.5, session_id="S-7"))

    assert len(calls) == 1, calls
    assert calls[0]["origin"] == "milestone", calls[0]
    assert col.upsert_calls == 1, "wrote more than once"


def test_fast_path_failure_is_visible_not_swallowed(monkeypatch, tmp_path, caplog):
    """A fast-path failure must be LOUD. A TypeError swallowed at DEBUG cost a day."""
    monkeypatch.setattr(palace, "_archive_root", lambda: tmp_path)

    col, _ = _install_fake_mempalace(monkeypatch, supports_lm=False)

    def exploding_add_drawer(collection, wing, room, content, source_file, chunk_index, agent):
        raise TypeError("add_drawer() got an unexpected keyword argument 'origin'")
    sys.modules["mempalace.miner"].add_drawer = exploding_add_drawer

    with caplog.at_level(logging.DEBUG):
        out = _run(palace.add_drawer("will fail fast", topic="probe", room="harness"))

    # The fallback still runs (and here, is allowed to fail) — but the WARNING must exist.
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("fast" in r.getMessage().lower() or "TypeError" in r.getMessage()
               for r in warnings), [r.getMessage() for r in caplog.records]
    assert palace.LAST_FAST_DRAW_ERROR, "no cause recorded for the report"


def test_fast_draw_failure_counter_increments(monkeypatch, tmp_path):
    """A countable failure, mirroring LAST_MINE_DIAGNOSIS — so the cause is reportable."""
    monkeypatch.setattr(palace, "_archive_root", lambda: tmp_path)
    _install_fake_mempalace(monkeypatch, supports_lm=False)

    def exploding(collection, wing, room, content, source_file, chunk_index, agent):
        raise TypeError("boom")
    sys.modules["mempalace.miner"].add_drawer = exploding

    before = palace.FAST_DRAW_FAILURES
    _run(palace.add_drawer("counts", topic="probe", room="harness"))
    assert palace.FAST_DRAW_FAILURES == before + 1


# ── the budget ────────────────────────────────────────────────────────────────

def test_mine_timeout_sized_to_measured_cost():
    """Measured worst legitimate mine today: 274.9 s (364 KB convo batch).
    The budget must clear that with headroom — and the pre-flight already bounds input."""
    assert palace.MINE_TIMEOUT_SEC >= 600, palace.MINE_TIMEOUT_SEC


def test_mine_timeout_env_overridable(monkeypatch):
    """The budget is a dial, not a constant: PALACE_MINE_TIMEOUT_SEC must move it."""
    import importlib
    monkeypatch.setenv("PALACE_MINE_TIMEOUT_SEC", "777")
    importlib.reload(palace)
    assert palace.MINE_TIMEOUT_SEC == 777


# ── substance, not exit codes ─────────────────────────────────────────────────

def test_filed_drawer_is_read_back_from_the_collection(monkeypatch, tmp_path):
    """The contract _drawer_visible depends on: the source_file is findable after filing."""
    monkeypatch.setattr(palace, "_archive_root", lambda: tmp_path)
    col, _ = _install_fake_mempalace(monkeypatch, supports_lm=False)

    _run(palace.add_drawer("visible content", topic="probe", room="harness"))

    hit = col.get(where={"source_file": list(col.rows.values())[0]["source_file"]}, limit=1)
    assert hit["ids"], "drawer not findable by source_file"


def test_fast_draw_never_calls_refresh_chroma_view_or_spawns_palace_worker(monkeypatch, tmp_path):
    """Windows palace-lock & HNSW reload wound (2026-11-19):
    1. When `add_drawer` succeeds in-process via `_fast_embed()`, the drawer is
       already in the shared in-process ChromaDB client and `_write_lock()`
       re-baselined `_freshness`. Calling `_refresh_chroma_view()` here clears
       `_clients` and `SharedSystemClient` without calling `client.close()`,
       forcing `_stamp_corridor_for_batch()` and `_drawer_visible()` to reload
       the entire 150k-drawer HNSW segment from disk and leaking the old
       Rust-side SQLite handle.
    2. `refresh_wake_up_cache()` / `wake_up()` must read `MemoryStack` in-process
       via `_run_mempalace_direct` instead of spawning `palace_worker.py` (which
       contends on `chroma.sqlite3` / `mine_palace_lock` on Windows and triggers
       the 14-minute `palace_add_drawer` / `palace_supersede_drawer` stall).
    """
    monkeypatch.setattr(palace, "_archive_root", lambda: tmp_path)
    col, _ = _install_fake_mempalace(monkeypatch, supports_lm=True)

    refresh_view_calls = []
    monkeypatch.setattr(palace, "_refresh_chroma_view", lambda: refresh_view_calls.append(1))

    worker_calls = []
    async def _forbid_worker(args, timeout):
        worker_calls.append(list(args))
        raise AssertionError(f"palace_worker subprocess must not be spawned for {args!r}")

    monkeypatch.setattr(palace, "_run_mempalace", _forbid_worker)

    wake_file = tmp_path / "wake_up.md"
    monkeypatch.setattr(palace, "_wake_up_file", lambda: wake_file)

    layers_mod = types.ModuleType("mempalace.layers")
    class FakeMemoryStack:
        def __init__(self, palace_path=None):
            self.palace_path = palace_path
        def wake_up(self, wing=None):
            return f"## L0\nin-process wake-up (wing={wing})"
    layers_mod.MemoryStack = FakeMemoryStack
    monkeypatch.setitem(sys.modules, "mempalace.layers", layers_mod)

    # Restore the real refresh_wake_up_cache (overridden by _install_fake_mempalace)
    import importlib
    real_refresh = palace.refresh_wake_up_cache.__wrapped__ if hasattr(palace.refresh_wake_up_cache, "__wrapped__") else None
    # Reloading would reset monkeypatches; instead test palace.wake_up and refresh_wake_up_cache directly:
    out = _run(palace.add_drawer("no worker spawn on fast draw", topic="fast-lock", room="harness"))
    assert "Filed to palace" in out
    assert refresh_view_calls == [], (
        "_refresh_chroma_view() must NOT run on the in-process fast-draw path; "
        "it belongs only to external subprocess mines (mine_batch_dir)"
    )


def test_wake_up_and_refresh_wake_up_cache_run_in_process_without_palace_worker(monkeypatch, tmp_path):
    """`wake_up()` and `refresh_wake_up_cache()` are read-only L0+L1 snapshots and
    must use `_run_mempalace_direct` in-process first instead of spawning a
    separate `palace_worker.py` subprocess on every drawer filing."""
    wake_file = tmp_path / "wake_up.md"
    monkeypatch.setattr(palace, "_wake_up_file", lambda: wake_file)
    monkeypatch.setattr(palace, "_palace_path", lambda: str(tmp_path / "palace"))

    layers_mod = types.ModuleType("mempalace.layers")
    class FakeMemoryStack:
        def __init__(self, palace_path=None):
            self.palace_path = palace_path
        def wake_up(self, wing=None):
            return f"Wake-up text\n===\nL0+L1 snapshot (wing={wing})"
    layers_mod.MemoryStack = FakeMemoryStack
    monkeypatch.setitem(sys.modules, "mempalace.layers", layers_mod)

    async def _forbid_worker(args, timeout):
        raise AssertionError(f"palace_worker subprocess must not be spawned for wake-up: {args!r}")
    monkeypatch.setattr(palace, "_run_mempalace", _forbid_worker)

    ok = _run(palace.refresh_wake_up_cache())
    assert ok is True
    assert "L0+L1 snapshot" in wake_file.read_text(encoding="utf-8")

    snap = _run(palace.wake_up(wing="hyperlane"))
    assert "L0+L1 snapshot (wing=hyperlane)" in snap


def test_fast_draw_mine_already_running_enqueues_immediately_without_mine_batch_dir(monkeypatch, tmp_path):
    """Boot-Gleaner lock collision wound (2026-11-19 19:52 CET):
    When `_fast_embed` raises `MineAlreadyRunning` (or any `"is held by PID"`
    lock error because the Boot Gleaner or Unmined Sweeper currently holds the
    palace lock), `add_drawer` must NOT fall back to `mine_batch_dir()` (which
    blocks the active turn for up to 150s-600s waiting on the background sweep).
    Instead, because the `.md` file and `_corridor` manifest are already safely
    written to `batch_dir`, `add_drawer` must enqueue `batch_dir` to
    `unmined_queue.jsonl` via `mine_guard.enqueue_failure` and return
    immediately (`[palace add] mine deferred`).
    """
    from harness import palace_mine_guard as mine_guard

    monkeypatch.setattr(palace, "_archive_root", lambda: tmp_path)
    _install_fake_mempalace(monkeypatch, supports_lm=True)

    class MineAlreadyRunning(RuntimeError):
        pass

    def locked_add_drawer(**kwargs):
        raise MineAlreadyRunning(
            "palace /tmp/palace is held by PID 143516 (mempalace --palace /tmp/palace); "
            "wait for it to finish or stop the holder before retrying"
        )

    sys.modules["mempalace.miner"].add_drawer = locked_add_drawer

    async def _forbid_mine_batch_dir(*args, **kwargs):
        raise AssertionError("mine_batch_dir must NEVER be called when _fast_embed hits MineAlreadyRunning")

    monkeypatch.setattr(palace, "mine_batch_dir", _forbid_mine_batch_dir)

    out = _run(palace.add_drawer("queued without blocking turn", topic="boot-lock", room="harness"))
    assert "[palace add] mine deferred" in out, out
    assert "143516" in out, out
    q = mine_guard.load_queue(tmp_path)
    assert len(q) == 1, q
    assert q[0]["agent"] == "agent-add"
    assert q[0]["diag"]["kind"] == "lock"
    assert q[0]["diag"]["holder_pid"] == 143516
