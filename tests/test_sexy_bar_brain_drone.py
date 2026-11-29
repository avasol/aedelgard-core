"""Acceptance tests — the sexy bar (Brain vs Drone, Heading:, Show-thinking).

Born 2026-10-20, from the operator's order while staring at the top-right of the
Tower: *"A |-> (currently selected drone) and a clearly visible difference between
Brain and Drone fields. Also the 'thinking' brain icon is a simple toggle right
now but people don't know what it does, so change that to be a 'Show thinking' tag
toggle using text instead of icons. I'd like Heading: as well instead of the
nothing it shows now. Basically redesign this whole bar to be aedelgard-sexy."*

The bar must now say what it is:

- **Heading:** a labelled corridor control (was a bare 🧭 select).
- **Brain:** an explicitly labelled field — the mind's rented brain.
- **Drone:** an explicitly labelled field, marked subordinate to the brain with a
  `|->` glyph, showing the currently selected worker drone (or a clear "none").
- **Show thinking:** a TEXT tag toggle, not a mystery 🧠 icon.

Existing invariants that MUST survive (test_helm.py / test_switch_capacity.py):
`id="compassDial"`, `id="status"`, `id="brainPill"`, `id="brainDrop"`,
`id="modelPicker"` (exactly once, in the bar), and `.keybar .status{flex:1`.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from tower.app import create_tower

ROOT = Path(__file__).resolve().parent.parent
CHAT_HTML = ROOT / "tower" / "templates" / "chat.html"
TEMPLATE = CHAT_HTML.read_text(encoding="utf-8")


def _keybar_slice() -> str:
    start = TEMPLATE.index('class="keybar"')
    end = TEMPLATE.index('class="stage"')
    return TEMPLATE[start:end]


# ── the field labels ────────────────────────────────────────────────────────


def test_heading_is_labelled():
    """A visible 'Heading:' word — the corridor control must name itself."""
    bar = _keybar_slice()
    assert "Heading" in bar, "the corridor control must carry a Heading label"
    assert 'id="compassDial"' in bar, "the dial itself must survive"


def test_brain_and_drone_are_distinct_labelled_fields():
    bar = _keybar_slice()
    assert "Brain" in bar, "the brain field must be labelled"
    assert "Drone" in bar, "the drone field must be labelled"
    # They are visually distinct blocks, not one run of text.
    assert 'id="brainField"' in bar
    assert 'id="droneField"' in bar


def test_drone_is_marked_subordinate_to_the_brain():
    """The `|->` glyph renders 'the drone answers to the brain'."""
    bar = _keybar_slice()
    assert "|->" in bar, "the subordinate-drone glyph |-> must be present"


def test_drone_field_shows_the_selected_drone():
    """The drone field has a live slot the JS fills with the selected model."""
    bar = _keybar_slice()
    assert 'id="dronePill"' in bar, "the drone field needs a pill to paint into"
    # And the script actually paints it from the drone endpoint.
    assert "dronePill" in TEMPLATE
    assert "/api/drone" in TEMPLATE, "the bar must read the drone from a real source"


def test_show_thinking_is_a_text_toggle_not_an_icon():
    """'Show thinking' in words — no lone 🧠 beside the brain.

    The toggle keeps its id (and behaviour) but its visible label is text.
    """
    bar = _keybar_slice()
    assert 'id="thinkToggle"' in bar
    # The visible content between the button tags is the words, not an emoji.
    start = bar.index('id="thinkToggle"')
    seg = bar[start:bar.index("</button>", start)]
    # Convoy 9 (SPEC_convoy9 F1): the mock labels it "Thinking" + level.
    assert "Thinking" in seg, "the toggle must be labelled in words"
    assert "🧠" not in seg, "the mystery brain icon must be gone from the toggle"


def test_bar_keeps_its_navigation_invariants():
    """The redesign must not evict what the Helm/capacity tests guard."""
    bar = _keybar_slice()
    for kept in ('id="compassDial"', 'id="status"', 'id="brainPill"',
                 'id="brainDrop"'):
        assert kept in bar, f"navigation lost from the bar: {kept}"
    assert bar.count('id="modelPicker"') == 1
    assert ".keybar .status{flex:1" in TEMPLATE


# ── the /api/drone surface the bar reads ────────────────────────────────────


def test_drone_endpoint_exists_and_is_json():
    app = create_tower(agent=None, scheduler=None)
    client = app.test_client()
    r = client.get("/api/drone")
    assert r.status_code == 200
    data = r.get_json()
    assert isinstance(data, dict)
    assert "selected" in data, "the bar needs a selected-drone field"
    assert "running" in data and "waiting" in data


def test_drone_endpoint_survives_no_configuration():
    """A body with no drone configured must answer cleanly, not 500."""
    app = create_tower(agent=None, scheduler=None)
    client = app.test_client()
    r = client.get("/api/drone")
    assert r.status_code == 200
    assert isinstance(r.get_json(), dict)
