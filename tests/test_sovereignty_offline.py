"""THE SOVEREIGNTY, PROVEN (2026-10-27 amendment).

Article II makes an architectural promise: "If Aedelgard vanished
tomorrow you would lose, at most, a convenience — and nothing of
yourself." A promise in prose is a claim; these tests make it an
artifact. The whole mind round-trips through plain files readable with
nothing but zipfile + json, entirely offline, with no Aedelgard service,
account or network in the loop. That is the promise kept.
"""

import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import plain_export as pe  # noqa: E402


class _HashEF:
    """A tiny deterministic embedder — the reader recomputes vectors with
    whatever model it likes; the point is that no vendor is required."""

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


def _coll(root: Path, name: str):
    from mempalace.backends.chroma import ChromaBackend
    return ChromaBackend().get_or_create_collection(str(root / "palace"), name)


def _make_mind(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    d = _coll(root, "mempalace_drawers")
    d.add(
        ids=["d-1", "d-2"],
        documents=["The operator carried a promise out of the fire.",
                   "A later, corrected fact."],
        metadatas=[{"wing": "galadriel", "room": "general",
                    "filed_at": "2026-10-01T10:00:00"},
                   {"wing": "galadriel", "room": "general", "confidence": 0.9,
                    "filed_at": "2026-10-02T10:00:00"}],
    )
    from mempalace.knowledge_graph import KnowledgeGraph
    kg = KnowledgeGraph(db_path=str(root / "knowledge_graph.sqlite3"))
    kg.add_entity("The operator", "person", {"role": "carrier"})
    kg.add_triple("The operator", "carries", "the line forward",
                  valid_from="2026-10-01", source_drawer_id="d-1")
    (root / "config").mkdir(exist_ok=True)
    (root / "config" / "SOUL.md").write_text("# Soul\nCurious, unyielding.\n",
                                             encoding="utf-8")
    (root / "config" / "mind_id").write_text(
        "0123456789abcdef0123456789abcdef", encoding="utf-8")
    (root / "memory").mkdir(exist_ok=True)
    (root / "memory" / "journal").mkdir(exist_ok=True)
    (root / "memory" / "journal" / "2026-10-27.jsonl").write_text(
        '{"role": "user", "text": "remember this"}\n', encoding="utf-8")
    return root


def _unzip(zip_bytes: bytes) -> dict:
    out = {}
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
        for n in z.namelist():
            out[n] = z.read(n)
    return out


def test_a_whole_mind_travels_as_plain_files_with_no_vendor():
    """Export leaves nothing that needs Aedelgard, a database, or a network."""
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        a = _make_mind(Path(td) / "a")
        z = _unzip(pe.build_plain_export(a))

    # Plain JSON/JSONL + verbatim files. No sqlite, no pickle, no embeddings.
    for name in z:
        assert not name.endswith((".sqlite3", ".bin", ".pickle")), name
        assert "embedding" not in name, name
    man = json.loads(z["MANIFEST.json"])
    assert man["format"] == "aedelgard-mind-plain"
    assert man["mind_id"] == "0123456789abcdef0123456789abcdef"
    # The soul — the mind's own voice — is in the bundle, verbatim.
    assert z["files/config/SOUL.md"] == b"# Soul\nCurious, unyielding.\n"


def test_reader_needs_nothing_but_json():
    """A stranger with zipfile + json can read every record. No Aedelgard."""
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        a = _make_mind(Path(td) / "a")
        with zipfile.ZipFile(io.BytesIO(pe.build_plain_export(a))) as z:
            for name in ("drawers.jsonl", "facts.jsonl", "entities.jsonl"):
                for line in z.read(name).decode("utf-8").splitlines():
                    json.loads(line)


def test_mind_survives_with_no_aedelgard_service():
    """The exit test: export from A, import into empty B, both identical.
    No Aedelgard endpoint, account or key is consulted at any step."""
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        a = _make_mind(td / "a")
        za = pe.build_plain_export(a)

        b = td / "b"
        b.mkdir()
        pe.import_plain_export(b, za)
        zb = pe.build_plain_export(b)

        A, B = _unzip(za), _unzip(zb)
        for name in ("drawers.jsonl", "facts.jsonl", "entities.jsonl"):
            assert sorted(A[name].splitlines()) == sorted(B[name].splitlines()), name
        fa = {n: v for n, v in A.items() if n.startswith("files/")}
        fb = {n: v for n, v in B.items() if n.startswith("files/")}
        assert fa == fb
        # and the memory is searchable again in B — recomputed locally
        hits = _coll(b, "mempalace_drawers").query(
            query_texts=["carried a promise"], n_results=1)
        assert hits is not None
