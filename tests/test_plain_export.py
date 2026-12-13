"""THE PLAIN EXPORT — acceptance tests (Mind Format §3, aedelgard-mind-format c811b5d).

A mind in text, readable with nothing but zipfile + json. The round trip is the
proof the format holds a whole mind: export A -> import into empty B -> export B
gives the same drawers, facts, entities and files.
"""
import io
import json
import zipfile
from pathlib import Path

import pytest

from harness import plain_export as pe


# ── offline embeddings: the reader recomputes vectors with whatever model it
# likes; in tests that is a tiny deterministic one (no model download, no network).

class _HashEF:
    def __init__(self):
        pass

    @staticmethod
    def name():
        return "test-hash"

    def is_legacy(self):
        return False

    def get_config(self):
        return {}

    @staticmethod
    def build_from_config(config):
        return _HashEF()

    def default_space(self):
        return "cosine"

    def supported_spaces(self):
        return ["cosine", "l2", "ip"]

    def __call__(self, input):
        import hashlib
        import numpy as np
        out = []
        for text in input:
            h = hashlib.sha256(text.encode("utf-8")).digest()
            v = np.frombuffer(h, dtype=np.uint8).astype("float32")[:16] + 1.0
            out.append(v / np.linalg.norm(v))
        return out

    def embed_query(self, input):
        return self(input)


@pytest.fixture(autouse=True)
def _offline_embeddings(monkeypatch):
    from mempalace.backends.chroma import ChromaBackend
    monkeypatch.setattr(ChromaBackend, "_resolve_embedding_function",
                        staticmethod(lambda **_: _HashEF()))


# ── fixture: a small but awkward mind ───────────────────────────────────────

def _coll(root: Path, name: str):
    from mempalace.backends.chroma import ChromaBackend
    return ChromaBackend().get_or_create_collection(str(root / "palace"), name)


def _make_mind(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    d = _coll(root, "mempalace_drawers")
    d.add(
        ids=["d-active", "d-old", "d-new", "d-retired", "d-unicode"],
        documents=[
            "An ordinary memory.",
            "The old fact, now wrong.",
            "The corrected fact.",
            "A memory let go, with a trace.",
            "Goethe: «Mehr Licht!» — 幽玄 🌙\nsecond line",
        ],
        metadatas=[
            {"wing": "galadriel", "room": "general", "hall": "aedelgard",
             "filed_at": "2026-10-01T10:00:00", "chunk_index": 0, "confidence": 0.75,
             "flag": True},
            {"wing": "galadriel", "room": "general", "filed_at": "2026-10-02T10:00:00",
             "lifecycle_status": "superseded", "superseded_by": "d-new"},
            {"wing": "galadriel", "room": "general", "filed_at": "2026-10-03T10:00:00",
             "lifecycle_status": "active", "origin": "correction"},
            {"wing": "galadriel", "room": "general", "filed_at": "2026-10-04T10:00:00",
             "lifecycle_status": "historical"},
            {"wing": "galadriel", "room": "projects", "filed_at": "2026-10-05T10:00:00"},
        ],
    )
    c = _coll(root, "mempalace_closets")
    c.add(ids=["c-1"], documents=["closet summary"],
          metadatas=[{"wing": "galadriel", "room": "general", "drawer_count": 3}])

    from mempalace.knowledge_graph import KnowledgeGraph
    kg = KnowledgeGraph(db_path=str(root / "knowledge_graph.sqlite3"))
    kg.add_entity("Ada Lovelace", "person", {"title": "mathematician"})
    kg.add_triple("Ada Lovelace", "prefers", "Direct commits", valid_from="2026-04-01",
                  source_drawer_id="d-active")
    kg.add_triple("Galadriel", "runs_on", "t4g", valid_from="2026-01-01",
                  source_file="MEMORY.md")
    kg.invalidate("Galadriel", "runs_on", "t4g", ended="2026-07-22")
    kg.add_triple("Galadriel", "runs_on", "workstation-1", valid_from="2026-07-22")

    files = {
        "config/SOUL.md": "# Soul\nCurious, unyielding.\n",
        "config/mind_id": "0123456789abcdef0123456789abcdef",
        "memory/2026-10-09.md": "- **10:00:** a day\n",
        "memory/journal/2026-10-09.jsonl": '{"role": "user", "text": "hi"}\n',
        "skills/canon.md": "# skill\n",
        "commands/hello": "#!/bin/sh\necho hi\n",
        "extensions/foo/manifest.json": '{"name": "foo"}\n',
        # must never travel:
        "extensions/trust.json": '{"foo": "approved"}',
        "config/keyring.json": '{"secret": "x"}',
        "memory/.corrupt-2026.md": "forensics",
        "tower/state.json": "{}",
    }
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (root / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-secret\n")
    (root / "bodies.json").write_text("[]")
    return root


def _read(zip_bytes: bytes) -> dict:
    out = {}
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        for n in z.namelist():
            out[n] = z.read(n)
    return out


def _lines(blob: bytes) -> list[dict]:
    return [json.loads(l) for l in blob.decode("utf-8").splitlines() if l.strip()]


def _export(root: Path) -> bytes:
    return pe.build_plain_export(root)


# ── shape ───────────────────────────────────────────────────────────────────

def test_shape_is_plain_json_with_no_database_files(tmp_path):
    a = _make_mind(tmp_path / "a")
    z = _read(_export(a))

    man = json.loads(z["MANIFEST.json"])
    assert man["format"] == "aedelgard-mind-plain"
    assert man["version"] == 1
    assert man["mind_id"] == "0123456789abcdef0123456789abcdef"
    assert man["exported_at"]
    assert man["counts"] == {"drawers": 6, "facts": 3, "entities": len(_lines(z["entities.jsonl"])),
                             "files": len([n for n in z if n.startswith("files/")])}

    for n in z:
        assert not n.endswith((".sqlite3", ".bin", ".pickle")), n
        assert not n.startswith(("palace/", "files/palace/", "files/tower/")), n
        assert "embedding" not in n

    drawers = _lines(z["drawers.jsonl"])
    by_id = {d["id"]: d for d in drawers}
    assert set(by_id) == {"d-active", "d-old", "d-new", "d-retired", "d-unicode", "c-1"}
    for d in drawers:
        assert set(d) >= {"id", "collection", "text", "meta"}
        assert "embedding" not in json.dumps(d)
        assert d["meta"]["status"] in {"active", "superseded", "historical"}
    assert by_id["c-1"]["collection"] == "closets"
    assert by_id["d-active"]["collection"] == "drawers"
    assert by_id["d-active"]["meta"]["status"] == "active"
    assert by_id["d-active"]["meta"]["chunk_index"] == 0
    assert by_id["d-active"]["meta"]["confidence"] == 0.75
    assert by_id["d-active"]["meta"]["flag"] is True
    assert by_id["d-old"]["meta"]["status"] == "superseded"
    assert by_id["d-old"]["meta"]["superseded_by"] == "d-new"
    assert by_id["d-retired"]["meta"]["status"] == "historical"
    assert by_id["d-unicode"]["text"] == "Goethe: «Mehr Licht!» — 幽玄 🌙\nsecond line"

    facts = _lines(z["facts.jsonl"])
    assert len(facts) == 3
    pref = next(f for f in facts if f["predicate"] == "prefers")
    assert pref["subject"] == "Ada Lovelace"
    assert pref["meta"]["subject_id"] == "ada_lovelace"
    assert pref["valid_from"] == "2026-04-01"
    assert pref["valid_to"] is None
    assert pref["source"] == "d-active"
    old = next(f for f in facts if f["object"] in ("t4g", "T4g") and f["predicate"] == "runs_on")
    assert old["valid_to"] == "2026-07-22"
    assert old["source"] == "MEMORY.md"

    ents = {e["id"]: e for e in _lines(z["entities.jsonl"])}
    assert ents["ada_lovelace"]["name"] == "Ada Lovelace"
    assert ents["ada_lovelace"]["type"] == "person"
    assert ents["ada_lovelace"]["properties"] == {"title": "mathematician"}

    names = {n for n in z if n.startswith("files/")}
    for want in ("files/config/SOUL.md", "files/config/mind_id", "files/memory/2026-10-09.md",
                 "files/memory/journal/2026-10-09.jsonl", "files/skills/canon.md",
                 "files/commands/hello", "files/extensions/foo/manifest.json"):
        assert want in names, want
    for never in ("files/extensions/trust.json", "files/config/keyring.json",
                  "files/memory/.corrupt-2026.md", "files/tower/state.json", "files/.env",
                  "files/bodies.json"):
        assert never not in names, never
    assert b"sk-ant-secret" not in b"".join(z.values())


def test_lines_are_sorted_and_deterministic(tmp_path):
    a = _make_mind(tmp_path / "a")
    z1, z2 = _read(_export(a)), _read(_export(a))
    for name in ("drawers.jsonl", "facts.jsonl", "entities.jsonl"):
        assert z1[name] == z2[name], name
        raw = z1[name].decode("utf-8").splitlines()
        for line in raw:
            assert line == json.dumps(json.loads(line), sort_keys=True, ensure_ascii=False)
    keys = [(d["collection"], d["id"]) for d in _lines(z1["drawers.jsonl"])]
    assert keys == sorted(keys)
    ids = [f["id"] for f in _lines(z1["facts.jsonl"])]
    assert ids == sorted(ids)


# ── the round trip: the proof ───────────────────────────────────────────────

def test_round_trip_export_import_export_is_identical(tmp_path):
    a = _make_mind(tmp_path / "a")
    za = _export(a)
    b = tmp_path / "b"
    b.mkdir()
    result = pe.import_plain_export(b, za)
    assert result["drawers"] == 6 and result["facts"] == 3
    zb = _export(b)
    A, B = _read(za), _read(zb)
    for name in ("drawers.jsonl", "facts.jsonl", "entities.jsonl"):
        assert sorted(A[name].splitlines()) == sorted(B[name].splitlines()), name
    fa = {n: v for n, v in A.items() if n.startswith("files/")}
    fb = {n: v for n, v in B.items() if n.startswith("files/")}
    assert fa == fb
    assert json.loads(B["MANIFEST.json"])["mind_id"] == "0123456789abcdef0123456789abcdef"
    # the imported memory is searchable again (vectors recomputed by the reader)
    hits = _coll(b, "mempalace_drawers").query(query_texts=["corrected fact"], n_results=1)
    assert hits is not None
    # an active memory with no stored lifecycle key gets none invented
    got = _coll(b, "mempalace_drawers").get(ids=["d-active"])
    metas = got["metadatas"] if isinstance(got, dict) else got.metadatas
    assert "lifecycle_status" not in metas[0]
    assert "status" not in metas[0]


def test_reader_needs_nothing_but_json(tmp_path):
    a = _make_mind(tmp_path / "a")
    with zipfile.ZipFile(io.BytesIO(_export(a))) as z:
        for name in ("drawers.jsonl", "facts.jsonl", "entities.jsonl"):
            for line in z.read(name).decode("utf-8").splitlines():
                json.loads(line)


# ── import refuses, and writes nothing when it does ─────────────────────────

def _snapshot(root: Path) -> set:
    return {p.relative_to(root).as_posix() for p in root.rglob("*")}


def test_import_refuses_a_mind_that_is_not_empty(tmp_path):
    za = _export(_make_mind(tmp_path / "a"))
    b = tmp_path / "b"
    _coll(b, "mempalace_drawers").add(ids=["x"], documents=["already here"],
                                      metadatas=[{"wing": "w", "room": "r", "added_by": "agent"}])
    before = _snapshot(b)
    with pytest.raises(pe.PlainImportError):
        pe.import_plain_export(b, za)
    assert _snapshot(b) == before

    c = tmp_path / "c"
    c.mkdir()
    from mempalace.knowledge_graph import KnowledgeGraph
    KnowledgeGraph(db_path=str(c / "knowledge_graph.sqlite3")).add_triple("a", "b", "c")
    before = _snapshot(c)
    with pytest.raises(pe.PlainImportError):
        pe.import_plain_export(c, za)
    assert _snapshot(c) == before


def test_import_refuses_a_mind_that_has_been_spoken_to(tmp_path):
    za = _export(_make_mind(tmp_path / "a"))
    b = tmp_path / "b"
    j = b / "memory" / "journal"
    j.mkdir(parents=True)
    (j / "2026-10-09.jsonl").write_text('{"role": "user", "content": "hello, mind"}\n')
    before = _snapshot(b)
    with pytest.raises(pe.PlainImportError) as e:
        pe.import_plain_export(b, za)
    assert "empty" in str(e.value).lower()
    assert _snapshot(b) == before


def test_import_accepts_a_freshly_seeded_body_and_replaces_its_seed(tmp_path):
    """A new body mines its config files at first launch, before anyone speaks.
    That body is still empty: the import replaces the seed, it does not mix with it."""
    za = _export(_make_mind(tmp_path / "a"))
    b = tmp_path / "b"
    (b / "config").mkdir(parents=True)
    (b / "config" / "SOUL.md").write_text("# a newborn seed\n")
    _coll(b, "mempalace_drawers").add(
        ids=["seed-1", "d-active"], documents=["seed soul", "seed with a colliding id"],
        metadatas=[{"wing": "w", "room": "config", "added_by": "first-run"},
                   {"wing": "w", "room": "config", "added_by": "first-run"}])
    result = pe.import_plain_export(b, za)
    assert result["drawers"] == 6
    A, B = _read(za), _read(_export(b))
    assert sorted(A["drawers.jsonl"].splitlines()) == sorted(B["drawers.jsonl"].splitlines())
    assert (b / "config" / "SOUL.md").read_text() == "# Soul\nCurious, unyielding.\n"


def _rezip(src: bytes, *, drop=(), add=None, replace=None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(src)) as zi, zipfile.ZipFile(buf, "w") as zo:
        for n in zi.namelist():
            if n in drop:
                continue
            data = (replace or {}).get(n, zi.read(n))
            zo.writestr(n, data)
        for n, data in (add or {}).items():
            zo.writestr(n, data)
    return buf.getvalue()


@pytest.mark.parametrize("evil", [
    "files/../escape.txt",
    "files/config/../../escape.txt",
    "files/config\\..\\escape.txt",
    "/files/config/abs.txt",
    "files//etc/passwd",
    "files/palace/chroma.sqlite3",
    "files/tower/state.json",
    "files/.env",
    "files/config/keyring.json",
    "files/extensions/trust.json",
    "files/memory/.corrupt-x.md",
])
def test_import_refuses_unsafe_files(tmp_path, evil):
    za = _export(_make_mind(tmp_path / "a"))
    man = json.loads(_read(za)["MANIFEST.json"])
    man["counts"]["files"] += 1
    bad = _rezip(za, add={evil: b"x"}, replace={"MANIFEST.json": json.dumps(man).encode()})
    b = tmp_path / "b"
    b.mkdir()
    with pytest.raises(pe.PlainImportError):
        pe.import_plain_export(b, bad)
    assert _snapshot(b) == set()
    assert not (tmp_path / "escape.txt").exists()


def test_import_refuses_bad_manifest_and_lines(tmp_path):
    za = _export(_make_mind(tmp_path / "a"))
    Z = _read(za)
    man = json.loads(Z["MANIFEST.json"])
    drawers = Z["drawers.jsonl"].decode().splitlines()
    cases = [
        _rezip(za, drop=("MANIFEST.json",)),
        _rezip(za, replace={"MANIFEST.json": json.dumps({**man, "format": "something-else"}).encode()}),
        _rezip(za, replace={"MANIFEST.json": json.dumps({**man, "version": 2}).encode()}),
        _rezip(za, replace={"MANIFEST.json": json.dumps(
            {**man, "counts": {**man["counts"], "drawers": 99}}).encode()}),
        _rezip(za, replace={"drawers.jsonl": ("\n".join(drawers + [drawers[0]]) + "\n").encode(),
                            "MANIFEST.json": json.dumps(
                                {**man, "counts": {**man["counts"], "drawers": 7}}).encode()}),
        _rezip(za, replace={"drawers.jsonl": b"{not json\n"}),
    ]
    for i, bad in enumerate(cases):
        b = tmp_path / f"b{i}"
        b.mkdir()
        with pytest.raises(pe.PlainImportError):
            pe.import_plain_export(b, bad)
        assert _snapshot(b) == set(), i


# ── the Tower routes ────────────────────────────────────────────────────────

def _tower(root: Path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(root / ".env"))
    from tower.app import create_tower
    return create_tower(agent=None, scheduler=None).test_client()


def test_export_route_downloads_the_plain_zip(tmp_path, monkeypatch):
    a = _make_mind(tmp_path / "a")
    c = _tower(a, monkeypatch)
    r = c.get("/api/mind/export-plain")
    assert r.status_code == 200
    assert r.mimetype == "application/zip"
    assert "attachment" in r.headers["Content-Disposition"]
    assert "aedelgard-mind-plain-" in r.headers["Content-Disposition"]
    z = _read(r.data)
    assert json.loads(z["MANIFEST.json"])["format"] == "aedelgard-mind-plain"


def test_import_route_gated_and_working(tmp_path, monkeypatch):
    za = _export(_make_mind(tmp_path / "a"))
    b = tmp_path / "b"
    b.mkdir()
    c = _tower(b, monkeypatch)

    def post(headers=None):
        return c.post("/api/mind/import-plain", headers=headers or {},
                      data={"file": (io.BytesIO(za), "mind.zip")},
                      content_type="multipart/form-data")

    assert post({"Origin": "https://evil.example"}).status_code == 403
    assert c.post("/api/mind/import-plain", data={},
                  content_type="multipart/form-data").status_code == 400

    r = post()
    assert r.status_code in (200, 202), r.data
    # the import may run in the background; the status route tells when it is done
    import time
    for _ in range(200):
        s = c.get("/api/mind/import-plain/status").get_json()
        if s.get("state") in ("done", "error"):
            break
        time.sleep(0.05)
    assert s["state"] == "done", s
    assert s["counts"]["drawers"] == 6 and s["counts"]["facts"] == 3
    assert s["restart_needed"] is True

    # a second import into the now non-empty mind is refused, readably
    r2 = post()
    if r2.status_code in (200, 202):
        for _ in range(200):
            s2 = c.get("/api/mind/import-plain/status").get_json()
            if s2.get("state") in ("done", "error"):
                break
            time.sleep(0.05)
        assert s2["state"] == "error" and "empty" in s2["error"].lower()
    else:
        assert r2.status_code == 409
        assert "empty" in r2.get_json()["error"].lower()


def test_the_mind_pages_offer_both():
    root = Path(__file__).resolve().parent.parent / "tower" / "templates"
    html = (root / "backup.html").read_text(encoding="utf-8")
    assert "/api/mind/export-plain" in html
    assert "/api/mind/import-plain" in (root / "backup.html").read_text(encoding="utf-8")


def test_write_plain_export_streams_to_a_file(tmp_path):
    """The real export goes to disk, not RAM (a mind of 80k memories must not
    need gigabytes); the bytes builder stays for small uses and tests."""
    a = _make_mind(tmp_path / "a")
    out = tmp_path / "out.zip"
    counts = pe.write_plain_export(a, out)
    assert counts == json.loads(_read(out.read_bytes())["MANIFEST.json"])["counts"]
    Z1, Z2 = _read(out.read_bytes()), _read(_export(a))
    assert set(Z1) == set(Z2)
    for name in ("drawers.jsonl", "facts.jsonl", "entities.jsonl"):
        assert Z1[name] == Z2[name]


def test_import_reports_progress(tmp_path):
    """Recomputing vectors takes about a minute per thousand memories; the page
    must show how far along it is, not a silent spinner."""
    za = _export(_make_mind(tmp_path / "a"))
    b = tmp_path / "b"
    b.mkdir()
    seen = []
    pe.import_plain_export(b, za, progress=lambda done, total: seen.append((done, total)))
    assert seen, "no progress reported"
    assert seen[-1] == (6, 6)
    assert all(t == 6 for _, t in seen)
    assert [d for d, _ in seen] == sorted(d for d, _ in seen)


def test_status_route_carries_progress(tmp_path, monkeypatch):
    za = _export(_make_mind(tmp_path / "a"))
    b = tmp_path / "b"
    b.mkdir()
    c = _tower(b, monkeypatch)
    s = c.get("/api/mind/import-plain/status").get_json()
    assert s["state"] == "idle" and s["done"] == 0 and s["total"] == 0
    r = c.post("/api/mind/import-plain", data={"file": (io.BytesIO(za), "mind.zip")},
               content_type="multipart/form-data")
    assert r.status_code == 202
    import time
    for _ in range(200):
        s = c.get("/api/mind/import-plain/status").get_json()
        if s["state"] in ("done", "error"):
            break
        time.sleep(0.05)
    assert s["state"] == "done", s
    assert s["done"] == 6 and s["total"] == 6
    html = (Path(__file__).resolve().parent.parent / "tower" / "templates" / "backup.html").read_text(encoding="utf-8")
    assert "a minute per 1,000 memories" in html


def test_import_verifies_content_addressed_media(tmp_path):
    """SPEC_media.md §6: a 64-hex media id is the sha256 of its file."""
    import hashlib
    from harness import media
    root = _make_mind(tmp_path / "a")
    png = b"\x89PNG\r\n\x1a\n" + b"\x07" * 40
    rec = media.register_bytes(root / "memory", png, "image", "image/png", "m.png")
    za = _export(root)
    good = tmp_path / "good"
    good.mkdir()
    pe.import_plain_export(good, za)
    assert (good / "memory" / "media" / rec["path"]).read_bytes() == png
    assert hashlib.sha256(png).hexdigest() == rec["id"]
    bad = _rezip(za, replace={f"files/memory/media/{rec['path']}": b"tampered"})
    b = tmp_path / "b"
    b.mkdir()
    with pytest.raises(pe.PlainImportError):
        pe.import_plain_export(b, bad)
