"""Acceptance tests — the sexy bar LAYOUT (the two-row helm, final shape).

Born 2026-10-20 from the operator's TWO corrections while staring at the live bar.

First correction (v1.28.13, the two-row grid):
    "The size of the Aedelgard button on the left should be equal to having at
     least 2 of the other rows lined up perfectly to the right."

Second correction — the FINAL shape the operator asked for, verbatim:
    "Row 1:  |-> Brain | Claude Opus 5 | |-> Drone | Claude Haiku 5 |
     Row 2:  only #show thinking and then finally the heading, which is aligned
     to the rightmost of Row 2."

So the right cluster is a 2×2 grid with named areas:

        col 1                 col 2
    row 1  BRAIN  [🧠 Opus]   |-> DRONE  [haiku]
    row 2  [Show thinking]    Heading: [🧭 galadriel]   (right-aligned)

- Row 1: the Brain field and the Drone field, side by side.
- Row 2: the Show-thinking toggle (left), and the Heading dial pushed to the
  FAR RIGHT of the row.
- The Drone is a peer of the Brain (both on row 1) — it is NEVER stacked under
  the Heading (the bug that shipped in 1.28.13).
- The brand anchor (`.ae-anchor`) is at least TWO right-hand rows tall.

Invariants that MUST survive (test_helm.py / test_sexy_bar_brain_drone.py):
`id="compassDial"`, `id="status"`, `id="brainPill"`, `id="brainDrop"`,
`id="modelPicker"` (exactly once, in the bar), and `.keybar .status{flex:1`.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHAT_HTML = ROOT / "tower" / "templates" / "chat.html"
TEMPLATE = CHAT_HTML.read_text(encoding="utf-8")


def _cluster_slice() -> str:
    """The visible two-row right cluster: from brainTop to the dropdown."""
    start = TEMPLATE.index('id="brainTop"')
    end = TEMPLATE.index('id="brainDrop"')
    return TEMPLATE[start:end]


def _keybar_slice() -> str:
    start = TEMPLATE.index('class="keybar"')
    end = TEMPLATE.index('class="stage"')
    return TEMPLATE[start:end]


def _style_css() -> str:
    start = TEMPLATE.index("<style>")
    end = TEMPLATE.index("</style>", start)
    return TEMPLATE[start:end]


def _css_rule(selector: str) -> str:
    css = _style_css()
    needle = selector + "{"
    if needle not in css:
        return ""
    i = css.index(needle)
    return css[i:css.index("}", i) + 1]


# ── the two-row grid ────────────────────────────────────────────────────────


def test_right_cluster_is_a_two_row_grid():
    """`.brain-top` must lay its children out on a grid, not a loose flex row."""
    seg = _css_rule(".brain-top")
    assert "display:grid" in seg, "the right cluster must be a grid"
    assert "grid-template-columns" in seg, "the cluster needs explicit columns"
    assert "grid-template-rows" in seg, "the cluster must declare explicit rows"


def test_brand_anchor_spans_two_rows():
    """The Aedelgard anchor is at least two cluster rows tall."""
    seg = _css_rule(".ae-anchor")
    assert "min-height" in seg or "--bar-row" in _style_css(), (
        "the brand anchor must be sized to span the two right-hand rows"
    )


# ── row 1: Brain | Drone ─────────────────────────────────────────────────────


def test_brain_and_drone_are_peers_on_row_one():
    """Brain and Drone share row 1, side by side (Brain first)."""
    cluster = _cluster_slice()
    i_brain = cluster.index('id="brainField"')
    i_drone = cluster.index('id="droneField"')
    assert i_brain < i_drone, "Brain sits left of Drone on row 1"
    bf = _css_rule("#brainField")
    df = _css_rule("#droneField")
    assert bf, "#brainField needs an explicit placement"
    assert df, "#droneField needs an explicit placement"
    # Same row: both pin to grid-row 1.
    assert "grid-row:1" in bf, "Brain is on row 1"
    assert "grid-row:1" in df, "Drone is on row 1 — a PEER of the brain"


def test_drone_is_never_stacked_under_the_heading():
    """The 1.28.13 bug: Drone fell under Heading. It must not recur."""
    df = _css_rule("#droneField")
    assert "grid-row:2" not in df, "Drone must not sit on row 2 (under Heading)"


# ── row 2: Show-thinking | Heading (right-aligned) ──────────────────────────


def test_show_thinking_and_heading_are_on_row_two():
    """Show-thinking and Heading share row 2."""
    tt = _css_rule("#thinkToggle")
    hf = _css_rule("#headingField")
    assert tt, "#thinkToggle needs an explicit placement"
    assert hf, "#headingField needs an explicit placement"
    assert "grid-row:2" in tt, "Show-thinking is on row 2"
    assert "grid-row:2" in hf, "Heading is on row 2"


def test_heading_is_right_aligned_on_row_two():
    """The Heading dial is pushed to the rightmost edge of row 2."""
    hf = _css_rule("#headingField")
    assert ("justify-self:end" in hf or "justify-self:flex-end" in hf
            or "justify-self:right" in hf), (
        "Heading must be right-aligned on row 2"
    )


def test_show_thinking_sits_left_of_the_heading_on_row_two():
    cluster = _cluster_slice()
    i_think = cluster.index('id="thinkToggle"')
    i_head = cluster.index('id="headingField"')
    assert i_think < i_head, "Show-thinking precedes Heading in row 2"


def test_heading_moved_into_the_cluster():
    """Heading lives inside the right cluster and brings the dial."""
    cluster = _cluster_slice()
    assert 'id="headingField"' in cluster
    assert 'id="compassDial"' in cluster


def test_think_toggle_leaves_the_brain_field():
    """Show-thinking is its own cell now — not buried inside #brainField."""
    cluster = _cluster_slice()
    bf_start = cluster.index('id="brainField"')
    bf_end = cluster.index('</div>', bf_start)
    assert 'id="thinkToggle"' not in cluster[bf_start:bf_end], (
        "the Show-thinking toggle must live on row 2, not inside the brain field"
    )


def test_brain_drop_stays_in_the_cluster():
    after = TEMPLATE[TEMPLATE.index('id="brainTop"'):TEMPLATE.index('class="ephemeral"')]
    assert 'id="brainDrop"' in after


# ── the fields keep their meaning ───────────────────────────────────────────


def test_brain_label_and_drone_label_and_glyph():
    bar = _keybar_slice()
    assert "Brain" in bar
    assert "Drone" in bar
    assert "|->" in bar, "the subordinate-drone glyph |-> must be present"


def test_show_thinking_is_a_text_toggle_not_an_icon():
    bar = _keybar_slice()
    start = bar.index('id="thinkToggle"')
    seg = bar[start:bar.index("</button>", start)]
    assert "Thinking" in seg and "Show thinking" not in seg  # SPEC_convoy9 F1.5
    assert "🧠" not in seg, "the mystery brain icon must be gone from the toggle"


# ── invariants that must survive the re-layout ──────────────────────────────


def test_navigation_invariants_survive():
    bar = _keybar_slice()
    for kept in ('id="compassDial"', 'id="status"', 'id="brainPill"',
                 'id="brainDrop"', 'id="dronePill"', 'id="thinkToggle"'):
        assert kept in bar, f"navigation lost from the bar: {kept}"
    assert bar.count('id="modelPicker"') == 1
    assert ".keybar .status{flex:1" in TEMPLATE
