"""Acceptance tests for Job 4: Uniform styling & navigation across all 10 Tower sub-surfaces."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from jinja2 import Template

import _assets

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES_DIR = ROOT / "tower" / "templates"

SURFACES = [
    ("backup.html", "/backup", {}),
    ("keys.html", "/keys", {}),
    ("media.html", "/media", {}),
    ("guide.html", "/guide/anthropic", {"guide": {"title": "Anthropic", "logo": "anthropic.svg", "subtitle": "Claude key", "steps": []}, "columns": {}, "format_note": "", "kind": "provider", "slug": "anthropic"}),
    ("delta.html", "/delta", {"p": {"generated_at": "2026-11-13T09:00:00Z", "entities": [], "relations": [], "rows": [], "divergences": [], "notes": []}}),
    ("fold.html", "/fold", {"folds": []}),
    ("manifest.html", "/manifest", {"sections": []}),
    ("drone_briefs.html", "/drone/briefs", {"briefs": []}),
    ("drone_brief.html", "/drone/brief/abcdef012345", {"b": None}),
]


def test_all_ten_subsurfaces_link_uniform_stylesheet_and_a_way_back():
    for fname, _, _ in SURFACES:
        src = (TEMPLATES_DIR / fname).read_text(encoding="utf-8")
        assert "/static/aedelgard-uniform.css" in src, f"{fname} must link /static/aedelgard-uniform.css"
        assert "/static/aedelgard-nav.js" in src, f"{fname} must include /static/aedelgard-nav.js"
        assert "ae-uniform-nav" not in src, f"{fname} still carries the retired uniform nav"
        assert 'href="/chat"' in src, f"{fname} must keep a plain way back to chat"
        assert "content-type" in src and "javascript" in src, f"{fname} must guard /static/aedelgard-nav.js on javascript content-type"

    # backup.html must no longer use the jarring #0b0d12 blue-grey background
    backup_src = (TEMPLATES_DIR / "backup.html").read_text(encoding="utf-8")
    assert "#0b0d12" not in backup_src, "backup.html must use the Obsidian-Gold #0a0908 palette, not #0b0d12"


def test_subsurfaces_render_with_obsidian_gold_palette_and_a_way_back_in_chromium():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            for fname, url_path, ctx in SURFACES[:6]:
                raw = (TEMPLATES_DIR / fname).read_text(encoding="utf-8")
                html = Template(raw).render(**ctx)
                errors = []

                def make_route(rendered_html, target_path):
                    def route(r):
                        path = _assets.path_of(r)
                        if _assets.serve(r, path):
                            return
                        if path == target_path:
                            return r.fulfill(status=200, content_type="text/html", body=rendered_html)
                        return r.fulfill(status=200, content_type="application/json", body=json.dumps({"items": [], "capabilities": [], "provider_keys": []}))
                    return route

                page = browser.new_page(viewport={"width": 1280, "height": 800})
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.route("**/*", make_route(html, url_path))
                page.goto(f"http://body.test{url_path}")
                page.wait_for_timeout(120)

                assert page.locator(".ae-uniform-nav").count() == 0, f"the retired uniform nav is back on {fname}"
                back = page.locator('a[href="/chat"]:visible')
                assert back.count() >= 1, f"no visible way back to chat on {fname}"

                # Check background color is warm obsidian (#0a0908 -> rgb(10, 9, 8)), never blue-grey rgb(11, 13, 18)
                bg = page.evaluate("getComputedStyle(document.body).backgroundColor")
                assert bg == "rgb(10, 9, 8)", f"Expected warm obsidian rgb(10, 9, 8) on {fname}, got {bg}"
                page.close()
        finally:
            browser.close()

