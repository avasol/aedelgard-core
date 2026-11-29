"""PROTECTED — job livery-inline-1 (docs/SPEC_signal_convoy.md §7).

No Tower page writes a livery colour straight onto an element."""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


# the literals the liveries replaced with tokens (tower/static/aedelgard-uniform.css :root)
LITERALS = [r"rgba\(\s*232\s*,\s*184\s*,\s*120\s*,", r"rgba\(\s*245\s*,\s*235\s*,\s*220\s*,",
            r"#e8b878\b", r"#0a0908\b", r"#100e0b\b", r"#0d0c0a\b", r"#161310\b", r"#14110d\b",
            r"#f1ece2\b", r"#e4ddd0\b", r"#cdc4b5\b", r"#8a8170\b"]
DECLARATION = re.compile(r"--[A-Za-z0-9-]+\s*:[^;}\"']*")
EXEMPT = "livery-exempt"


def _literals(text: str) -> list[tuple[int, str]]:
    """(line number, literal) for every token-able colour that is not inside a
    custom-property declaration and not on a line marked livery-exempt."""
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if EXEMPT in line:
            continue
        bare = DECLARATION.sub("", line)
        for pat in LITERALS:
            out += [(n, m.group(0)) for m in re.finditer(pat, bare, flags=re.I)]
    return out


# ── §7 livery-inline-1 ─────────────────────────────────────────────────────

PAGES = sorted(p.name for p in (ROOT / "tower/templates").glob("*.html")
               if p.name not in ("setup.html", "loading.html"))


@pytest.mark.parametrize("page", PAGES)
def test_no_page_writes_a_livery_colour_straight_onto_an_element(page):
    """Every colour a livery owns must come through a token, in style blocks,
    in style attributes and in styles built by script alike. A literal that
    truly cannot be a token stays only on a line marked livery-exempt, with
    the reason beside it."""
    text = (ROOT / "tower/templates" / page).read_text(encoding="utf-8")
    assert _literals(text) == [], page
    for n, line in enumerate(text.splitlines(), 1):
        if EXEMPT in line:
            assert re.search(EXEMPT + r"\s*:\s*\S", line), f"{page}:{n} an exemption must say why"


def test_exemptions_stay_rare():
    marked = sum(p.read_text(encoding="utf-8").count(EXEMPT) for p in (ROOT / "tower/templates").glob("*.html"))
    assert marked <= 6, "an exemption is for what cannot be a token, not for what is tedious"
