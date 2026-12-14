"""Corridors meet tunnels (harness/palace_tunnels.py).

A corridor search can also recall from the same rooms in other wings, through
MemPalace's own tunnels (upstream mempalace.palace_graph, public API). The
corridor's own results stay first and unchanged; the tunnel finds come in a
separate, labelled section; following a tunnel is not recorded.
"""
import subprocess
import sys

import pytest

from harness import palace, palace_tunnels

_BUILD = r"""
import sys, chromadb
col = chromadb.PersistentClient(path=sys.argv[1]).get_or_create_collection("mempalace_drawers")
rows = [("a1", "A", "ridge", "migration"), ("a2", "A", "ridge", "migration"),
        ("b1", "B", "ridge", ""), ("c1", "C", "harbour", ""), ("d1", "D", "solo", "")]
col.add(ids=[r[0] for r in rows], documents=[f"note {r[0]}" for r in rows],
        metadatas=[{"wing": r[1], "room": r[2], "corridor": r[3]} for r in rows],
        embeddings=[[float(i), 1.0, 0.0] for i in range(len(rows))])
"""


@pytest.fixture
def palace_dir(tmp_path):
    p = tmp_path / "palace"
    subprocess.run([sys.executable, "-c", _BUILD, str(p)], check=True, timeout=120)
    return p


def test_related_places_uses_upstream_tunnels(palace_dir):
    from mempalace.config import MempalaceConfig
    from mempalace.palace_graph import create_tunnel
    assert palace_tunnels.related_places(str(palace_dir), [("A", "ridge")]) == [
        {"wing": "B", "room": "ridge", "via": "ridge", "kind": "shared room"}]
    create_tunnel("A", "ridge", "C", "harbour", label="same coast",
                  config=MempalaceConfig(palace_path=str(palace_dir)))
    got = palace_tunnels.related_places(str(palace_dir), [("A", "ridge")])
    assert [(g["wing"], g["room"], g["kind"]) for g in got] == [
        ("B", "ridge", "shared room"), ("C", "harbour", "explicit tunnel")]


def test_tunnel_lines_label_and_skip_duplicates(palace_dir):
    drawers = [{"id": "a1", "wing": "A", "room": "ridge"}]
    calls = []

    def recall(w, r):
        calls.append((w, r))
        return [{"id": "a1", "text": "dup"}, {"id": "b1", "text": "the ridge, seen from B", "distance": 0.2}]
    out = palace_tunnels.tunnel_lines(str(palace_dir), drawers, recall)
    assert calls == [("B", "ridge")]
    assert out[0].startswith("**Through tunnels** (MemPalace)")
    assert "### ↔ B / ridge  (tunnel: ridge, shared room)  _(d=0.200)_" in out
    assert "the ridge, seen from B" in out and "dup" not in out


def test_tunnel_failure_never_costs_the_corridor(monkeypatch):
    monkeypatch.setattr(palace_tunnels, "related_places", lambda *a, **k: 1 / 0)
    assert palace_tunnels.tunnel_lines("/nope", [{"wing": "A", "room": "r"}], lambda w, r: []) == []


def test_search_appends_tunnels_only_when_asked(palace_dir, monkeypatch):
    import mempalace.backends.chroma as mc

    def fake_scoped(query, path, fetch_n, hall=None, room=None, wing=None, corridor=None,
                    include_stale=False, **_):
        if corridor:
            return [{"id": "a1", "text": "corridor note", "wing": "A", "room": "ridge", "corridor": "migration",
                     "distance": 0.1}]
        return [{"id": f"{wing}-x", "text": f"tunnel note from {wing}", "wing": wing, "room": room,
                 "distance": 0.3}]
    monkeypatch.setattr(palace, "_palace_path", lambda: str(palace_dir))
    monkeypatch.setattr(palace, "scoped_vector_search", fake_scoped)
    monkeypatch.setattr(palace, "_journal_fallback", lambda *a, **k: "")
    monkeypatch.setattr(mc, "hnsw_capacity_status", lambda *a, **k: {"status": "ok", "diverged": False})
    plain = palace.search("ridge", corridor="migration")
    assert "corridor note" in plain and "Through tunnels" not in plain
    out = palace.search("ridge", corridor="migration", follow_tunnels=True)
    assert out.index("### 1. A / ridge") < out.index("**Through tunnels**")
    assert "tunnel note from B" in out


def test_tool_exposes_follow_tunnels():
    from harness.tools import TOOL_DEFINITIONS
    spec = next(t for t in TOOL_DEFINITIONS if t["name"] == "palace_search")
    assert spec["input_schema"]["properties"]["follow_tunnels"]["type"] == "boolean"


def test_related_places_holds_palace_io_lock(monkeypatch):
    import sys
    import types
    from harness import palace_io

    events = []

    class RecordingLock:
        def __init__(self):
            self.depth = 0

        def __enter__(self):
            self.depth += 1
            events.append("enter")
            return self

        def __exit__(self, exc_type, exc, tb):
            events.append("exit")
            self.depth -= 1

    lock = RecordingLock()
    monkeypatch.setattr(palace_io, "LOCK", lock)

    fake_cfg_mod = types.ModuleType("mempalace.config")

    class FakeCfg:
        def __init__(self, palace_path):
            self.palace_path = palace_path

    fake_cfg_mod.MempalaceConfig = FakeCfg

    fake_graph_mod = types.ModuleType("mempalace.palace_graph")
    fake_graph_mod.invalidate_graph_cache = lambda: events.append(("invalidate", lock.depth))

    def fake_build_graph(config=None):
        events.append(("build_graph", lock.depth))
        return ({"ridge": {"wings": ["A", "B"]}}, [])

    def fake_follow_tunnels(wing, room, config=None, record=True):
        events.append(("follow_tunnels", lock.depth, record))
        return [{"connected_wing": "C", "connected_room": "harbour", "label": "coast"}]

    fake_graph_mod.build_graph = fake_build_graph
    fake_graph_mod.follow_tunnels = fake_follow_tunnels

    fake_pkg = types.ModuleType("mempalace")
    monkeypatch.setitem(sys.modules, "mempalace", fake_pkg)
    monkeypatch.setitem(sys.modules, "mempalace.config", fake_cfg_mod)
    monkeypatch.setitem(sys.modules, "mempalace.palace_graph", fake_graph_mod)

    got = palace_tunnels.related_places("/tmp/fake-palace", [("A", "ridge")])
    assert [(g["wing"], g["room"], g["kind"]) for g in got] == [
        ("B", "ridge", "shared room"),
        ("C", "harbour", "explicit tunnel"),
    ]
    assert ("build_graph", 1) in events, f"build_graph must run inside palace_io.LOCK; got {events}"
    assert ("follow_tunnels", 1, False) in events, f"follow_tunnels must run inside palace_io.LOCK; got {events}"
    assert lock.depth == 0


def test_search_forwards_include_stale_to_tunnel_recall(tmp_path, monkeypatch):
    import sys
    import types

    pdir = tmp_path / "palace"
    pdir.mkdir()

    seen_calls = []

    def fake_scoped(query, path, fetch_n, hall=None, room=None, wing=None, corridor=None,
                    include_stale=False, **_):
        seen_calls.append({"corridor": corridor, "wing": wing, "room": room, "include_stale": include_stale})
        if corridor:
            return [{"id": "a1", "text": "corridor note", "wing": "A", "room": "ridge",
                     "corridor": "migration", "distance": 0.1}]
        return [{"id": f"{wing}-x", "text": f"tunnel note from {wing}", "wing": wing,
                 "room": room, "distance": 0.3}]

    fake_chroma = types.ModuleType("mempalace.backends.chroma")
    fake_chroma.hnsw_capacity_status = lambda *a, **k: {"status": "ok", "diverged": False}
    fake_backends = types.ModuleType("mempalace.backends")
    fake_backends.chroma = fake_chroma
    fake_pkg = types.ModuleType("mempalace")
    fake_pkg.backends = fake_backends
    monkeypatch.setitem(sys.modules, "mempalace", fake_pkg)
    monkeypatch.setitem(sys.modules, "mempalace.backends", fake_backends)
    monkeypatch.setitem(sys.modules, "mempalace.backends.chroma", fake_chroma)

    monkeypatch.setattr(palace, "_palace_path", lambda: str(pdir))
    monkeypatch.setattr(palace, "scoped_vector_search", fake_scoped)
    monkeypatch.setattr(palace, "_journal_fallback", lambda *a, **k: "")
    monkeypatch.setattr(
        palace_tunnels,
        "related_places",
        lambda path, places, max_places=5: [{"wing": "B", "room": "ridge", "via": "ridge", "kind": "shared room"}],
    )

    out_active = palace.search("ridge", corridor="migration", follow_tunnels=True, include_stale=False)
    assert "tunnel note from B" in out_active
    tunnel_active = [c for c in seen_calls if c["corridor"] is None]
    assert tunnel_active == [{"corridor": None, "wing": "B", "room": "ridge", "include_stale": False}]

    seen_calls.clear()
    out_stale = palace.search("ridge", corridor="migration", follow_tunnels=True, include_stale=True)
    assert "tunnel note from B" in out_stale
    tunnel_stale = [c for c in seen_calls if c["corridor"] is None]
    assert tunnel_stale == [{"corridor": None, "wing": "B", "room": "ridge", "include_stale": True}]

