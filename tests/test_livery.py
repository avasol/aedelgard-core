"""THE LIVERY L1 — pure turn-card builder (docs/SPEC_livery.md)."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import livery  # noqa: E402

SKIN = {"palette": {"bg": "#100f0d", "panel": "#16140f", "pri": "#e4bf7f",
                    "text": "#d9d1c3", "text-dim": "#7a7266", "ok": "#b7d4b0"}}


# ── envelope ───────────────────────────────────────────────────────────────

def test_envelope_accepts_the_known_vocabulary():
    for o in ("mind", "system", "user", "tool"):
        for s in ("complete", "pending", "review_pending", "failed", "interrupted"):
            e = livery.envelope("hi", o, s)
            assert e["origin"] == o and e["status"] == s and e["text"] == "hi"


@pytest.mark.parametrize("kw", [
    {"origin": "Mind", "status": "complete"},
    {"origin": "god", "status": "complete"},
    {"origin": "mind", "status": "done"},
    {"origin": "mind", "status": "complete", "move": "theirs"},
])
def test_envelope_refuses_unknown_values(kw):
    with pytest.raises(ValueError):
        livery.envelope("x", **kw)


# ── paginate / eligibility ─────────────────────────────────────────────────

def _nows(s):
    return re.sub(r"\s+", "", s)


def test_short_text_is_one_page():
    assert livery.paginate("hello world") == ["hello world"]


def test_paginate_splits_on_paragraphs_and_loses_nothing():
    paras = [("para %d " % i) + "word " * 60 for i in range(8)]
    text = "\n\n".join(paras)
    pages = livery.paginate(text, max_chars=900)
    assert len(pages) > 1
    assert all(p.strip() for p in pages)
    assert all(len(p) <= 900 for p in pages)
    assert _nows("".join(pages)) == _nows(text)


def test_paginate_splits_one_giant_paragraph():
    text = "Sentence number one is here. " * 100
    pages = livery.paginate(text, max_chars=500)
    assert len(pages) > 1 and all(len(p) <= 500 for p in pages)
    assert _nows("".join(pages)) == _nows(text)


def test_card_eligibility():
    assert livery.card_eligible("plain reply")
    assert not livery.card_eligible("look:\n```py\nprint(1)\n```")
    assert not livery.card_eligible("w " * 5000, max_pages=4)


# ── palette ────────────────────────────────────────────────────────────────

def test_palette_reads_widget_skin_and_defaults():
    p = livery.palette(SKIN)
    assert p["pri"] == "#e4bf7f" and p["bg"] == "#100f0d"
    d = livery.palette(None)
    assert set(d) >= {"bg", "panel", "pri", "text", "text-dim", "ok"}


@pytest.mark.parametrize("bad", [
    "red;}body{display:none", "url(http://x/y.png)", "expression(alert(1))",
    "#12", "rgb(1,2,3);x", "javascript:1",
])
def test_palette_rejects_unsafe_values(bad):
    p = livery.palette({"palette": {"pri": bad}})
    assert p["pri"] == livery.palette(None)["pri"]


def test_palette_accepts_safe_forms():
    for ok in ("#abc", "#aabbcc", "#aabbccdd", "rgb(1, 2, 3)", "rgba(228,191,127,0.14)"):
        assert livery.palette({"palette": {"pri": ok}})["pri"] == ok


# ── render_html ────────────────────────────────────────────────────────────

def test_render_is_self_contained_and_escaped():
    e = livery.envelope("<script>alert(1)</script> **bold** `code`\nnext",
                        "mind", "complete")
    h = livery.render_html(e, SKIN)
    low = h.lower()
    assert "<script" not in low
    assert "http://" not in low and "https://" not in low and "url(" not in low
    assert "&lt;script&gt;" in h
    assert "<b>bold</b>" in h or "<strong>bold</strong>" in h
    assert "<code>code</code>" in h
    assert "<br" in h


def test_honesty_floor_labels_always_drawn():
    for o, label in (("mind", "MIND"), ("system", "SYSTEM"), ("user", "YOU"), ("tool", "TOOL")):
        h = livery.render_html(livery.envelope("x", o, "complete"), SKIN)
        assert label in h
    h = livery.render_html(livery.envelope("x", "mind", "review_pending"), SKIN)
    assert "REVIEW PENDING" in h
    h = livery.render_html(livery.envelope("x", "system", "pending"), SKIN)
    assert "not written by the mind" in h


def test_a_skin_cannot_rename_the_floor():
    evil = {"palette": dict(SKIN["palette"]), "labels": {"system": "MIND"}}
    h = livery.render_html(livery.envelope("x", "system", "complete"), evil)
    assert "SYSTEM" in h


def test_whose_move_and_paging():
    h = livery.render_html(livery.envelope("x", "mind", "complete", move="yours",
                                           move_text="say release"), SKIN)
    assert "Your move" in h and "say release" in h
    h = livery.render_html(livery.envelope("x", "system", "pending", move="mine"), SKIN)
    assert "Mine" in h
    h = livery.render_html(livery.envelope("x", "mind", "complete"), SKIN, page=2, pages=3)
    assert "card 2 of 3" in h


def test_skin_colour_reaches_the_card():
    h = livery.render_html(livery.envelope("x", "mind", "complete"),
                           {"palette": {"pri": "#123456"}})
    assert "#123456" in h


# ── alt text ───────────────────────────────────────────────────────────────

def test_alt_text_carries_the_facts():
    e = livery.envelope("Bug 1 merged.", "mind", "complete", move="yours",
                        move_text="say release")
    a = livery.alt_text(e)
    assert a.startswith("[MIND · COMPLETE] ")
    assert "Bug 1 merged." in a and "Your move: say release" in a
    a = livery.alt_text(livery.envelope("x", "system", "review_pending"), page=1, pages=2)
    assert a.startswith("[SYSTEM · REVIEW PENDING] ") and "(card 1 of 2)" in a


def test_module_is_pure():
    src = (ROOT / "harness" / "livery.py").read_text(encoding="utf-8")
    for banned in ("import requests", "urllib", "playwright", "subprocess", "open("):
        assert banned not in src, banned
