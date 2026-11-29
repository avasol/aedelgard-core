"""A restored mind must not be mined again (crossing rehearsal, 2026-10-10).

Field finding: after a vault homecoming the palace held 81,551 drawers but no
`.seeded` marker, so seed_palace() re-mined config/ and memory/ into the full
palace: +6,238 duplicate drawers in ten minutes of one pegged core before the
Tower could even answer. A palace that already holds drawers IS seeded.
"""
import importlib.util
import sqlite3
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture()
def bl():
    spec = importlib.util.spec_from_file_location(
        "body_launch_reseed", REPO / "packaging" / "common" / "body_launch.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _palace(root: Path, rows: int):
    p = root / "palace"
    p.mkdir(parents=True)
    c = sqlite3.connect(p / "chroma.sqlite3")
    c.execute("create table embeddings (id integer primary key, segment_id text, embedding_id text)")
    c.executemany("insert into embeddings (segment_id, embedding_id) values (?, ?)",
                  [("s", f"d{i}") for i in range(rows)])
    c.commit(); c.close()
    (root / "config").mkdir(); (root / "config" / "SOUL.md").write_text("x")
    (root / "memory").mkdir(); (root / "memory" / "2026-10-10.md").write_text("y")
    return p


def _spy(monkeypatch):
    import mempalace.cli
    calls = []
    monkeypatch.setattr(mempalace.cli, "main", lambda: calls.append(1))
    return calls


def test_restored_palace_without_marker_is_not_mined(bl, monkeypatch, tmp_path):
    p = _palace(tmp_path, 3)
    calls = _spy(monkeypatch)
    bl.seed_palace(tmp_path)
    assert calls == []
    assert (p / ".seeded").exists()          # remembered for next boot


def test_empty_palace_is_still_seeded(bl, monkeypatch, tmp_path):
    _palace(tmp_path, 0)
    calls = _spy(monkeypatch)
    bl.seed_palace(tmp_path)
    assert calls                              # init + mines ran


def test_no_palace_is_still_seeded(bl, monkeypatch, tmp_path):
    (tmp_path / "config").mkdir(); (tmp_path / "config" / "SOUL.md").write_text("x")
    calls = _spy(monkeypatch)
    bl.seed_palace(tmp_path)
    assert calls


def test_unreadable_db_falls_back_to_seeding(bl, monkeypatch, tmp_path):
    p = tmp_path / "palace"; p.mkdir()
    (p / "chroma.sqlite3").write_bytes(b"not a database" * 3000)
    (tmp_path / "config").mkdir(); (tmp_path / "config" / "SOUL.md").write_text("x")
    calls = _spy(monkeypatch)
    bl.seed_palace(tmp_path)                  # never fatal
    assert calls
