"""THE LIVERY — polish after the first real renders (2026-10-24 17:25).

Seen on real PNGs: (1) ctx printed raw ("ctx 0.064"); (2) a dim subtitle
near-invisible on a skin whose text-dim is too close to its panel; (3) the
generic ◆ mark where the skin has its own; (4) a system card drawing its
dividers in the mind's colour instead of its own blue line.
"""
import re

import pytest

from harness import livery


def _lum(hexc):
    h = hexc.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _env(**kw):
    base = dict(text="hello", origin="mind", status="complete")
    base.update(kw)
    return livery.envelope(base.pop("text"), base.pop("origin"), base.pop("status"), **base)


# ── (1) ctx reads like a human wrote it ───────────────────────────────────────

@pytest.mark.parametrize("ctx, want", [
    ((63525, 1000000), "ctx 63,525 / 1,000,000 · 6.4%"),
    ((1200, 200000), "ctx 1,200 / 200,000 · 0.6%"),
    (0.064, "ctx 6.4%"),
    (0.5, "ctx 50.0%"),
    ("63k", "ctx 63k"),
])
def test_ctx_is_formatted(ctx, want):
    html = livery.render_html(_env(ctx=ctx))
    assert want in html
    assert "ctx 0.064" not in html


def test_ctx_tuple_with_zero_window_does_not_crash():
    html = livery.render_html(_env(ctx=(10, 0)))
    assert "ctx 10 / 0" in html


# ── (2) the contrast guard ────────────────────────────────────────────────────

LOW = {"palette": {"bg": "#0b0d10", "panel": "#0e1116", "pri": "#c9d4e0",
                   "text": "#d8dee6", "text-dim": "#344050", "ok": "#9ccf9a"}}
PAPER = {"palette": {"bg": "#f4efe4", "panel": "#fbf7ee", "pri": "#7a4b1e",
                     "text": "#f0ead8", "text-dim": "#e6dfcc", "ok": "#2f6b3a"}}


@pytest.mark.parametrize("skin", [LOW, PAPER])
def test_text_and_dim_meet_aa_against_the_panel(skin):
    p = livery.palette(skin)
    assert _contrast(p["text"], p["panel"]) >= 4.5
    assert _contrast(p["text-dim"], p["panel"]) >= 4.5


def test_a_passing_skin_is_left_exactly_as_written():
    good = {"palette": {"panel": "#191512", "text": "#efe6da", "text-dim": "#b5a592"}}
    assert _contrast("#b5a592", "#191512") >= 4.5
    p = livery.palette(good)
    assert p["text"] == "#efe6da" and p["text-dim"] == "#b5a592"


def test_guarded_colours_stay_safe_hex():
    for skin in (LOW, PAPER):
        p = livery.palette(skin)
        for k in ("text", "text-dim"):
            assert re.fullmatch(r"#[0-9a-f]{6}", p[k]), p[k]


def test_guard_never_touches_pri_or_ok():
    p = livery.palette(LOW)
    assert p["pri"] == "#c9d4e0" and p["ok"] == "#9ccf9a"


def test_rgb_dim_is_guarded_too():
    skin = {"palette": {"panel": "#0e1116", "text-dim": "rgb(52, 64, 80)"}}
    p = livery.palette(skin)
    assert _contrast(p["text-dim"], p["panel"]) >= 4.5


# ── (3) the skin's own mark ───────────────────────────────────────────────────

def test_skin_mark_replaces_the_generic_diamond():
    html = livery.render_html(_env(), skin={"mark": "🧝"})
    assert "🧝" in html and "◆" not in html


def test_mark_is_escaped_and_short():
    html = livery.render_html(_env(), skin={"mark": "<script>x</script>"})
    assert "<script>x" not in html
    long = livery.render_html(_env(), skin={"mark": "ABCDEFGHIJ"})
    assert "ABCDEFGHIJ" not in long and "◆" in long


def test_system_cards_keep_their_clock_mark():
    html = livery.render_html(_env(origin="system"), skin={"mark": "🧝"})
    assert "⏱️" in html and "🧝" not in html


def test_default_mark_unchanged_without_a_skin_mark():
    assert "◆" in livery.render_html(_env())


# ── (4) system cards draw their own lines ─────────────────────────────────────

def test_system_card_dividers_use_the_system_line():
    skin = {"palette": {"pri": "#ff0000"}}
    sys_html = livery.render_html(_env(origin="system"), skin=skin)
    assert "border-bottom:1px solid #40566b" in sys_html
    assert "border-top:1px solid #40566b" in sys_html
    assert "solid #ff0000" not in sys_html
    mind_html = livery.render_html(_env(), skin=skin)
    assert "border-bottom:1px solid #ff0000" in mind_html
