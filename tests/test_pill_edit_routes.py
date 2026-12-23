"""YOUR OWN PILLS, KEPT — the store behind /api/pill-edits."""
import json

from tower import pill_edit_routes as pe


def test_save_keeps_and_forgets(tmp_path):
    pe.save(tmp_path, "g:abc", ["Wait a day", "Wait a day"], ["Ship it tonight", " "])
    stored = json.loads((tmp_path / "config" / "pill_edits.json").read_text(encoding="utf-8"))
    assert stored["g:abc"]["removed"] == ["Wait a day"]
    assert stored["g:abc"]["added"] == ["Ship it tonight"]
    pe.save(tmp_path, "g:abc", [], [])
    assert pe._load(tmp_path) == {}


def test_only_the_newest_rows_are_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "_KEEP", 3)
    for n in range(5):
        pe.save(tmp_path, f"h:{n}", ["x"], [])
    assert sorted(pe._load(tmp_path)) == ["h:2", "h:3", "h:4"]
