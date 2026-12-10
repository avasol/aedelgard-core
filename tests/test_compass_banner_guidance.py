"""Red-first acceptance tests for Compass Gap 3 (banner widening guidance + recent closed corridors)."""
from __future__ import annotations

from harness import compass


def test_compass_banner_replaces_empty_corridor_myth_and_lists_recent_closed(tmp_path, monkeypatch):
    """Gap 3: banner_text() must not claim 'cast wider only if the corridor comes back empty',
    must guide omitting corridor= for cross-project recall, and must surface recent closed corridor slugs."""
    monkeypatch.setattr(compass, "_registry_path", lambda: tmp_path / "corridors.json")
    monkeypatch.setattr(compass, "_kg", lambda *a, **kw: None)

    compass.set_compass("alpha-site", "Build alpha site", set_by="mind")
    compass.clear_compass("done")
    compass.set_compass("beta-api", "Build beta api", set_by="mind")
    compass.clear_compass("done")
    compass.set_compass("gamma-core", "Build gamma core", set_by="mind")

    text = compass.banner_text()
    assert text is not None
    assert "comes back empty" not in text.lower(), f"stale empty-corridor myth still present:\n{text}"
    assert "corridor=" in text
    assert "beta_api" in text and "alpha_site" in text, f"recent closed corridor slugs missing:\n{text}"
    # The currently open corridor should not be listed as a closed corridor
    closed_lines = [line for line in text.splitlines() if "closed" in line.lower()]
    assert closed_lines, f"expected a recent closed corridors line:\n{text}"
    assert "gamma_core" not in closed_lines[0], f"active corridor listed as closed:\n{closed_lines[0]}"


def test_compass_banner_without_closed_corridors_omits_closed_line(tmp_path, monkeypatch):
    """When no prior closed corridors exist, banner_text() omits the closed-corridors line."""
    monkeypatch.setattr(compass, "_registry_path", lambda: tmp_path / "corridors.json")
    monkeypatch.setattr(compass, "_kg", lambda *a, **kw: None)

    compass.set_compass("solo-project", "Only project", set_by="mind")
    text = compass.banner_text()
    assert text is not None
    assert "comes back empty" not in text.lower()
    assert "recent closed" not in text.lower()
