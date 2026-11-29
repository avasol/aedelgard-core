"""PROTECTED — job scar-ladder-ui-1 (docs/SPEC_palace_convoy.md §12).

/scars: the escalation ladder, server-rendered. Needs job scar-ladder-1 first."""
from __future__ import annotations

import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SCARS = [
    {"id": "S001", "date": "2026-03-01", "corridor": "lighthouse", "text": "Before a deploy, read the <b>diff</b>."},
    {"id": "S003", "date": "2026-04-02", "corridor": "", "text": "Check the clock before scheduling."},
]
DRAFTS = [{"slug": "DRAFT_read-the-diff", "target": "read-the-diff", "scar_id": "S001", "orphan": False}]


@pytest.fixture
def html(monkeypatch, tmp_path):
    from harness import graft, scar_ladder, scars
    from tower.app import create_tower
    root = Path(tempfile.mkdtemp(prefix="ae-scars-"))
    (root / "config").mkdir()
    (root / "memory").mkdir()
    agent = MagicMock()
    agent.memory.config_dir, agent.memory.memory_dir = str(root / "config"), str(root / "memory")
    monkeypatch.setenv("MEMPALACE_PATH", str(tmp_path / "no-palace"))       # corrections: unknown
    monkeypatch.setattr(scars, "list_scars", lambda: SCARS)
    monkeypatch.setattr(graft, "list_drafts", lambda: DRAFTS)
    monkeypatch.setattr(scar_ladder, "blessed", lambda *a, **k: [])
    resp = create_tower(agent=agent, scheduler=None).test_client().get("/scars")
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


def test_five_rungs_bottom_to_top_with_honest_counts(html):
    rungs = re.findall(r'<li[^>]*class="[^"]*\bsl-rung\b[^"]*"[^>]*data-rung="([a-z]+)"', html)
    assert rungs == ["correction", "notice", "instruction", "skill", "guard"]
    for label in ("Correction", "Pattern notice", "Standing instruction", "Skill", "Code guard"):
        assert label in html
    # no palace here, and the body never records notices or guards: three rungs say so
    assert html.lower().count("not recorded") == 3
    assert re.search(r'data-rung="instruction"[^>]*>.*?class="[^"]*\bsl-count\b[^"]*"[^>]*>\s*2\s*<', html, re.S)


def test_each_scar_sits_on_its_rung_and_its_text_is_escaped(html):
    scars = dict(re.findall(r'data-scar="(S\d+)"[^>]*data-at="([a-z]+)"', html))
    assert scars == {"S001": "skill", "S003": "instruction"}
    assert "read the &lt;b&gt;diff&lt;/b&gt;" in html and "<b>diff</b>" not in html
    assert "lighthouse" in html and "DRAFT_read-the-diff" in html
    assert re.search(r"2\s*/\s*12", html)                                    # the cap: used / max


def test_page_wears_the_uniform_cloth_and_leads_back_to_chat(html):
    # Amended 2026-11-20 with the owner's consent: the uniform sidebar was retired,
    # so the page no longer carries .ae-uniform-nav and nav.js no longer lists
    # routes; it keeps the cloth and its own way back to chat instead.
    assert "/static/aedelgard-uniform.css" in html and "ae-uniform-nav" not in html
    assert "/static/aedelgard-nav.js" in html and "content-type" in html and "javascript" in html
    assert "http://" not in html and "https://" not in html
    assert 'href="/chat"' in html
    assert (ROOT / "tower/templates/scars.html").is_file()
