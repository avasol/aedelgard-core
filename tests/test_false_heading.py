"""THE FALSE HEADING (v0.21.3) — placeholder seed pointers must never become
corridors, and bodies already wounded must self-heal at boot.

Field wound (2026-07-16, a friend testing the body): the broker's seed
identity ships active_vision.txt containing the literal string
"active_vision"; migrate_legacy_vision adopted it as a corridor, so the
compass pill permanently read "🧭 active_vision" on every summoned body.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from harness import compass


@pytest.fixture(autouse=True)
def _tmp_registry(tmp_path, monkeypatch):
    """Point the corridor registry (and palace parent) at a temp dir."""
    monkeypatch.setattr(compass, "registry_path",
                        lambda: tmp_path / "corridors.json")
    # Silence the KG mirror — no palace in these tests.
    monkeypatch.setattr(compass, "_kg", lambda *a: None)
    yield


def _write_pointer(tmp_path, content):
    cfg = tmp_path / "config"
    cfg.mkdir(exist_ok=True)
    (cfg / "active_vision.txt").write_text(content, encoding="utf-8")
    return cfg


def test_placeholder_pointer_is_not_adopted(tmp_path):
    cfg = _write_pointer(tmp_path, "active_vision")
    result = compass.migrate_legacy_vision(cfg)
    assert result is None
    assert compass.current() is None
    assert not (cfg / "active_vision.txt").exists()  # retired regardless


def test_placeholder_case_and_whitespace(tmp_path):
    cfg = _write_pointer(tmp_path, "  Active_Vision \n")
    assert compass.migrate_legacy_vision(cfg) is None
    assert compass.current() is None


def test_real_pointer_still_adopted(tmp_path):
    cfg = _write_pointer(tmp_path, "aedelgard")
    result = compass.migrate_legacy_vision(cfg)
    assert result is not None and result["name"] == "aedelgard"
    assert compass.current()["set_by"] == "migration"
    assert not (cfg / "active_vision.txt").exists()


def test_wounded_body_heals_at_boot(tmp_path):
    """A corridor already adopted from the placeholder closes on next boot."""
    cfg = tmp_path / "config"
    cfg.mkdir()
    compass.set_compass("active_vision", set_by="migration")
    assert compass.current() is not None
    compass.migrate_legacy_vision(cfg)  # no pointer file; corridors exist
    assert compass.current() is None
    hist = compass.history(5)
    assert hist[0]["closed_reason"].startswith("placeholder heading")


def test_user_chosen_placeholder_name_is_kept(tmp_path):
    """Aimed, not semantic: a USER who deliberately names a corridor
    'active_vision' keeps it — only migration-adopted ones heal."""
    cfg = tmp_path / "config"
    cfg.mkdir()
    compass.set_compass("active_vision", set_by="user")
    compass.migrate_legacy_vision(cfg)
    cur = compass.current()
    assert cur is not None and cur["set_by"] == "user"


def test_memory_overlay_wiring_is_dom_deferred():
    """THE OPEN DRAWER: the overlay script precedes the #memOvl markup, so
    the wiring must be deferred to DOMContentLoaded — parse-time binding
    finds nothing and the Memory button dies silently."""
    html = (Path(__file__).resolve().parents[1]
            / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    assert "_initMemOvl" in html
    # v0.21.6 THE OPEN DOORS: init routed through _initAspects — the DEFERRAL
    # is the invariant, the exact function name is not.
    assert "_initMemOvl();" in html  # actually invoked, not just defined
    assert "document.addEventListener('DOMContentLoaded', _initAspects)" in html
    # the markup must still exist, after the script
    assert html.index("_initMemOvl") < html.index('id="memOvl"')
