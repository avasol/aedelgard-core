"""The Tower palace map shows drawers only (mempalace >= 3.12).

3.12 files bookkeeping rows beside the drawers: the convo miner's registry row
(ingest_mode=registry, id _reg_...) and the format miner's empty-file sentinel
(is_sentinel, id sentinel_...). They carry a wing and room, so a raw-SQL reader
would count and draw them. 3.12 also stores a string it had to escape behind
"\\x01mpesc:"; the map shows it as written.
"""
import chromadb

from harness import palace_map


def _palace(path):
    col = chromadb.PersistentClient(path=str(path)).get_or_create_collection(palace_map.COLLECTION)
    rows = [
        ("d1", "a real memory", {"wing": "w", "room": "r"}),
        ("d2", "\x01mpesc:nul\\0here", {"wing": "w", "room": "r", "_mempalace_escaped": True}),
        ("_reg_abc", "[registry] x.md", {"wing": "w", "room": "_registry", "ingest_mode": "registry"}),
        ("sentinel_w_abc", "[empty]", {"wing": "w", "room": "documents", "is_sentinel": True}),
        ("s2", "flagged only", {"wing": "w", "room": "documents", "is_sentinel": True}),
    ]
    col.add(ids=[r[0] for r in rows], documents=[r[1] for r in rows],
            metadatas=[r[2] for r in rows], embeddings=[[float(i), 1.0, 0.0] for i in range(len(rows))])


def test_overview_counts_drawers_not_bookkeeping(tmp_path):
    _palace(tmp_path)
    out = palace_map.overview(str(tmp_path))
    assert out["total"] == 2
    assert [r["room"] for r in out["rooms"]] == ["r"]


def test_unescape():
    assert palace_map.unescape("\x01mpesc:a\\0b\\\\c\\u00E9") == "a\x00b\\cé"
    assert palace_map.unescape("plain \\0 text") == "plain \\0 text"
    assert palace_map.unescape(None) is None
