"""Provenance survives a full `mine` without a patched miner.

The fast path binds origin/confidence/session at write time. A drawer that went
through `mempalace mine` instead (fast path failed, or a queued re-mine) used
to get them from a patched miner.py that read the drawer file's header. That
read now happens in the harness, after the mine (harness/palace_provenance.py, called from palace.mine_batch_dir).
"""
from harness import palace_provenance


class _FakeCol:
    def __init__(self, rows):
        self.rows = rows  # id -> metadata
        self.updates = []

    def get(self, *, where, include=None):
        src = where["source_file"]
        ids = [i for i, m in self.rows.items() if m.get("source_file") == src]
        return {"ids": ids, "metadatas": [dict(self.rows[i]) for i in ids]}

    def update(self, *, ids, metadatas):
        self.updates.append(list(ids))
        for i, m in zip(ids, metadatas):
            self.rows[i] = m


def _drawer_file(path, header):
    path.write_text("# Agent-filed drawer\n\n" + header + "\n---\n\nbody text\n",
                    encoding="utf-8")


def test_header_is_stamped_onto_every_chunk(tmp_path):
    f = tmp_path / "d.md"
    _drawer_file(f, "- filed: 2026-12-12\n- origin: correction\n- confidence: 0.6\n"
                    "- session: s-42\n- mind_version: 1.28.175\n")
    col = _FakeCol({
        "c0": {"source_file": str(f), "chunk_index": 0},
        "c1": {"source_file": str(f), "chunk_index": 1},
        "other": {"source_file": "elsewhere.md"},
    })
    assert palace_provenance.stamp_batch(tmp_path, None, lambda: col) == 2
    for i in ("c0", "c1"):
        m = col.rows[i]
        assert (m["origin"], m["confidence"], m["session_id"], m["mind_version"]) == (
            "correction", 0.6, "s-42", "1.28.175")
    assert "origin" not in col.rows["other"]


def test_existing_values_are_kept_but_unknown_origin_is_filled(tmp_path):
    f = tmp_path / "d.md"
    _drawer_file(f, "- origin: decision\n- confidence: 0.9\n")
    col = _FakeCol({
        "kept": {"source_file": str(f), "origin": "correction", "confidence": 0.3},
        "filled": {"source_file": str(f), "origin": "unknown", "confidence": 1.0},
    })
    palace_provenance.stamp_batch(tmp_path, [str(f)], lambda: col)
    assert col.rows["kept"]["origin"] == "correction"
    assert col.rows["kept"]["confidence"] == 0.3
    assert col.rows["filled"]["origin"] == "decision"
    assert col.rows["filled"]["confidence"] == 1.0  # present, so not overwritten


def test_an_explicit_empty_aim_stamps_nothing(tmp_path):
    f = tmp_path / "d.md"
    _drawer_file(f, "- origin: decision\n")
    col = _FakeCol({"c0": {"source_file": str(f)}})
    assert palace_provenance.stamp_batch(tmp_path, [], lambda: col) == 0
    assert col.updates == []


def test_files_without_a_header_are_left_alone(tmp_path):
    f = tmp_path / "log.md"
    f.write_text("just a daily log\nno directives here\n", encoding="utf-8")
    col = _FakeCol({"c0": {"source_file": str(f)}})
    assert palace_provenance.stamp_batch(tmp_path, None, lambda: col) == 0
    assert col.updates == []


def test_malformed_confidence_is_skipped():
    got = palace_provenance.parse_header("- origin: Decision\n- confidence: high\n")
    assert got == {"origin": "decision"}
