"""Red-first acceptance tests for Compass Gap 4 (diary_write stamps open corridor metadata)."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from harness import compass, palace_diary, palace_mine_guard


class _FakeDiaryCol:
    def __init__(self):
        self.added = []
        self.stored = {}
        self.updated = []

    def add(self, *, ids, documents, metadatas):
        self.added.append({"ids": list(ids), "documents": list(documents), "metadatas": list(metadatas)})
        for i, m in zip(ids, metadatas):
            self.stored[i] = dict(m)

    def get(self, *, ids, include=None):
        return {
            "ids": [i for i in ids if i in self.stored],
            "metadatas": [dict(self.stored[i]) for i in ids if i in self.stored],
        }

    def update(self, *, ids, metadatas):
        self.updated.append({"ids": list(ids), "metadatas": list(metadatas)})
        for i, m in zip(ids, metadatas):
            self.stored[i] = dict(m)


def _fake_mcp(col, *, chunk_size=100):
    def fake_tool_diary_write(*, agent_name, entry, topic):
        eid = "diary_wing_agent_single_001"
        col.stored[eid] = {"wing": f"wing_{agent_name}", "room": "diary", "topic": topic}
        return {"success": True, "entry_id": eid}

    return SimpleNamespace(
        _config=SimpleNamespace(chunk_size=chunk_size),
        sanitize_content=lambda s: s,
        sanitize_name=lambda s, *_a: s,
        _get_collection=lambda create=True: col,
        tool_diary_write=fake_tool_diary_write,
    )


def test_chunked_diary_write_stamps_open_corridor(tmp_path, monkeypatch):
    """Gap 4: oversized diary_write (_write_diary_chunks) must stamp corridor & corridor_name."""
    col = _FakeDiaryCol()
    mcp = _fake_mcp(col, chunk_size=40)
    monkeypatch.setattr(palace_mine_guard, "probe_mine_lock", lambda _p: None)
    monkeypatch.setattr(compass, "current", lambda: {"slug": "project_alpha", "name": "project-alpha"})

    long_entry = "First reflection sentence. " * 6
    with patch.dict("sys.modules", {"mempalace": SimpleNamespace(mcp_server=mcp), "mempalace.mcp_server": mcp}):
        out = palace_diary.diary_write(
            long_entry, topic="evening", agent_name="agent",
            palace_path=str(tmp_path), archive_root=tmp_path,
        )

    assert "Diary entry saved" in out
    assert len(col.added) == 1
    assert len(col.added[0]["metadatas"]) >= 2
    for md in col.added[0]["metadatas"]:
        assert md.get("corridor") == "project_alpha"
        assert md.get("corridor_name") == "project-alpha"


def test_single_chunk_diary_write_stamps_open_corridor(tmp_path, monkeypatch):
    """Gap 4: single-chunk diary_write must still delegate to tool_diary_write AND stamp corridor metadata."""
    col = _FakeDiaryCol()
    mcp = _fake_mcp(col, chunk_size=500)
    monkeypatch.setattr(palace_mine_guard, "probe_mine_lock", lambda _p: None)
    monkeypatch.setattr(compass, "current", lambda: {"slug": "project_alpha", "name": "project-alpha"})

    with patch.dict("sys.modules", {"mempalace": SimpleNamespace(mcp_server=mcp), "mempalace.mcp_server": mcp}):
        out = palace_diary.diary_write(
            "Short reflection.", topic="evening", agent_name="agent",
            palace_path=str(tmp_path), archive_root=tmp_path,
        )

    assert "Diary entry saved" in out
    md = col.stored.get("diary_wing_agent_single_001") or {}
    assert md.get("corridor") == "project_alpha"
    assert md.get("corridor_name") == "project-alpha"


def test_diary_write_when_drifting_omits_corridor_keys(tmp_path, monkeypatch):
    """When no corridor is open (compass.current() is None), corridor keys must be omitted."""
    col = _FakeDiaryCol()
    mcp = _fake_mcp(col, chunk_size=40)
    monkeypatch.setattr(palace_mine_guard, "probe_mine_lock", lambda _p: None)
    monkeypatch.setattr(compass, "current", lambda: None)

    long_entry = "Drifting reflection sentence. " * 6
    with patch.dict("sys.modules", {"mempalace": SimpleNamespace(mcp_server=mcp), "mempalace.mcp_server": mcp}):
        out = palace_diary.diary_write(
            long_entry, topic="drift", agent_name="agent",
            palace_path=str(tmp_path), archive_root=tmp_path,
        )

    assert "Diary entry saved" in out
    for md in col.added[0]["metadatas"]:
        assert "corridor" not in md
        assert "corridor_name" not in md
