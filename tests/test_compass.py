"""The Compass corridor — lifecycle, migration, banner, deference.

Pure-filesystem tests: MEMPALACE_PATH is pointed at a temp dir so the
registry (corridors.json, a palace sibling) lands there. The KG mirror is
best-effort and must never fail an op — exercised implicitly (no KG present).
"""

import json
import os

import pytest

from harness import compass


@pytest.fixture(autouse=True)
def temp_palace(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMPALACE_PATH", str(tmp_path / "palace"))
    yield tmp_path


def test_empty_registry_means_drifting():
    assert compass.current() is None
    assert compass.history() == []
    assert compass.banner_text() is None


def test_set_opens_corridor_and_banner_carries_it():
    c = compass.set_compass("bakery-website", "Ship the ordering page.")
    assert c["slug"] == "bakery_website"
    assert c["closed_at"] is None
    assert compass.current()["name"] == "bakery-website"
    banner = compass.banner_text()
    assert "bakery-website" in banner
    assert 'corridor="bakery_website"' in banner
    assert "Ship the ordering page." in banner


def test_reaim_closes_previous_and_keeps_history():
    compass.set_compass("alpha")
    compass.set_compass("beta")
    hist = compass.history()
    assert [c["name"] for c in hist] == ["beta", "alpha"]
    assert hist[1]["closed_at"] is not None  # alpha closed
    assert compass.current()["name"] == "beta"


def test_same_heading_updates_bearing_not_new_corridor():
    compass.set_compass("alpha", "v1")
    compass.set_compass("alpha", "v2")
    hist = compass.history()
    assert len(hist) == 1
    assert hist[0]["bearing"] == "v2"


def test_clear_closes_but_never_deletes():
    compass.set_compass("alpha")
    closed = compass.clear_compass("done")
    assert closed["closed_reason"] == "done"
    assert compass.current() is None
    assert compass.history()[0]["name"] == "alpha"  # corridor walked remains


def test_clear_when_unset_is_honest_noop():
    assert compass.clear_compass() is None


def test_user_set_heading_flagged_for_deference():
    compass.set_compass("thesis", set_by="user")
    banner = compass.banner_text()
    assert "set by user" in banner
    assert "do not" in banner.lower()  # the deference clause is spoken


def test_empty_name_refused():
    with pytest.raises(ValueError):
        compass.set_compass("   ")


def test_registry_is_readable_on_purpose(temp_palace):
    compass.set_compass("alpha", "bearing text")
    raw = json.loads(compass.registry_path().read_text())
    assert raw[0]["name"] == "alpha"  # plain JSON, inspectable


def test_migration_adopts_legacy_vision(tmp_path):
    cfg = tmp_path / "config"
    (cfg / "visions").mkdir(parents=True)
    (cfg / "active_vision.txt").write_text("old-project")
    (cfg / "visions" / "old-project.md").write_text("# The old charter")
    c = compass.migrate_legacy_vision(cfg)
    assert c["name"] == "old-project"
    assert c["set_by"] == "migration"
    assert "old charter" in c["bearing"]
    # THE TRUE NAME (2026-07-15): adopted, then the pointer is retired.
    assert not (cfg / "active_vision.txt").exists()


def test_migration_noop_when_corridors_exist(tmp_path):
    compass.set_compass("current-work")
    cfg = tmp_path / "config"
    cfg.mkdir(exist_ok=True)
    (cfg / "active_vision.txt").write_text("stale-pointer")
    assert compass.migrate_legacy_vision(cfg) is None
    assert compass.current()["name"] == "current-work"
    # the stale pointer is residue — retired even when nothing migrates
    assert not (cfg / "active_vision.txt").exists()


def test_migration_retires_empty_pointer(tmp_path):
    """The field case (field install): an EMPTY active_vision.txt
    lingering in config. Nothing to adopt — the file still goes."""
    cfg = tmp_path / "config"
    cfg.mkdir(exist_ok=True)
    (cfg / "active_vision.txt").write_text("")
    assert compass.migrate_legacy_vision(cfg) is None
    assert not (cfg / "active_vision.txt").exists()


def test_migration_noop_when_no_legacy(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir(exist_ok=True)
    assert compass.migrate_legacy_vision(cfg) is None


def test_slug_normalisation():
    assert compass.slug("Bakery Website!") == "bakery_website"
    assert compass.slug("a--b  c") == "a_b_c"


# ── Stamping + scoped-search plumbing (mocked collection — the chroma
#    contract is exact-match get + in-place update, same as the proven
#    living-memory lifecycle path) ──

class _FakeCol:
    def __init__(self, ids, metas):
        self._ids, self._metas = ids, metas
        self.updated = None
        self.last_where = None

    def get(self, where=None, include=None, ids=None):
        self.last_where = where
        return {"ids": self._ids, "metadatas": self._metas}

    def update(self, ids, metadatas):
        self.updated = (ids, metadatas)


def test_stamp_batch_stamps_open_corridor(tmp_path, monkeypatch):
    from harness import palace as pal
    compass.set_compass("bakery-website")
    batch = tmp_path / "batch"
    batch.mkdir()
    f = batch / "note.md"
    f.write_text("hello")
    fake = _FakeCol(["id1"], [{"room": "general"}])
    monkeypatch.setattr(pal, "_drawers_collection", lambda: fake)
    n = pal._stamp_corridor_for_batch(batch)
    assert n == 1
    assert fake.last_where == {"source_file": {"$in": [str(f)]}}
    ids, metas = fake.updated
    assert ids == ["id1"]
    assert metas[0]["corridor"] == "bakery_website"
    assert metas[0]["corridor_name"] == "bakery-website"
    assert metas[0]["room"] == "general"  # existing metadata preserved


def test_stamp_batch_noop_when_drifting(tmp_path, monkeypatch):
    from harness import palace as pal
    batch = tmp_path / "batch"
    batch.mkdir()
    (batch / "note.md").write_text("hello")
    fake = _FakeCol(["id1"], [{}])
    monkeypatch.setattr(pal, "_drawers_collection", lambda: fake)
    assert pal._stamp_corridor_for_batch(batch) == 0
    assert fake.updated is None  # no corridor open → no mutation


def test_banner_leaves_opening_glyphs_to_stable_prompt():
    c = compass.set_compass("project-x")
    banner = compass.banner_text()
    for rune in ["導", "करुणा", "誠", "冒", "助", "विवेक"]:
        assert rune not in banner
