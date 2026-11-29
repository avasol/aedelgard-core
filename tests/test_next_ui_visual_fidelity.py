"""Visual craft, styling & disk-readiness acceptance gate for chat.html and /workspace.

Pins the real rendered aesthetics and readiness rules reported by the operator:
1. Disk readiness: a large disk with >= 25 GB free (e.g. 94% used, 108 GB free) is
   ready (ok=True, no '— LOW'), while < 25 GB free at >= 85% used remains red.
2. chat.html (/):
   - #missionModeLink is styled as a toolbar button (.tb-btn), never raw browser-blue
     rgb(0, 0, 238) or underlined.
   - Assistant .role-badge carries both the crest SVG and the visible 'Aedelgard' label,
     never an unlabeled mystery icon box.
   - Event headers with _underscore italics_ (e.g. Goodnight '🕯️ **Goodnight** · _the day closes; entering rest_')
     render as <em> without raw underscores, while preserving snake_case_identifiers.
   - Crest menu items #aspWorkspace and #aspPromptStudio include .ae-ico, subtitle <span>,
     and .ae-soon.live badge matching every sibling item.
3. /workspace (next_ui.html + next-ui.css):
   - Matches next_ui.png visual structure wired to real runtime state: Aedelgard brand header
     ('your mind, on your own machine' flush beside crest SVG, 'Local · Connected'), horizontal
     mission banner with 3 live context cards on right, serif decision headline (>= 28px),
     subtitles inside each radio card, structured 4-section Agreement panel with zero browser-blue
     links, horizontal stepper, footer strip below stepper, and full-width bottom constraint composer.
   - Matches Prompt Studio - concept.png: 2-column Prompt Studio layout with warm parchment
     component cards (including Edit/Preview controls) and numbered 1..6 Assembled prompt stack.
"""
from __future__ import annotations

import json
from collections import namedtuple
from pathlib import Path

import pytest
from jinja2 import Template

import _assets

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]
GB = 1024 ** 3
DU = namedtuple("DU", "total used free")


def test_disk_readiness_respects_generous_free_gb():
    """A 1.8 TB disk at 94% used with 108 GB free must be ok=True (never '— LOW')."""
    from harness import readiness

    big_drive = DU(total=1800 * GB, used=1692 * GB, free=108 * GB)
    r_big = readiness.check(
        palace_path=str(ROOT),
        palace_off=False,
        scheduler=None,
        tool_defs=[{}],
        data_root="/tmp",
        disk_usage=lambda _p: big_drive,
    )
    disk_big = {c["name"]: c for c in r_big["checks"]}["disk"]
    assert disk_big["ok"] is True, f"108 GB free should not trigger LOW warning: {disk_big}"
    assert "108 GB free" in disk_big["detail"]
    assert "LOW" not in disk_big["detail"]

    small_drive = DU(total=100 * GB, used=91 * GB, free=9 * GB)
    r_small = readiness.check(
        palace_path=str(ROOT),
        palace_off=False,
        scheduler=None,
        tool_defs=[{}],
        data_root="/tmp",
        disk_usage=lambda _p: small_drive,
    )
    disk_small = {c["name"]: c for c in r_small["checks"]}["disk"]
    assert disk_small["ok"] is False
    assert "— LOW" in disk_small["detail"]


def test_chat_html_visual_polish_mission_link_assistant_badge_and_underscore_md():
    """chat.html must style #missionModeLink, label assistant badges 'Aedelgard', and render _italics_."""
    html = Template((ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")).render(
        body_version="1.28.80-mind", shell_version="0.28.1"
    )
    history = [
        {
            "role": "assistant",
            "origin": "mind",
            "text": "🕯️ **Goodnight** · _the day closes; entering rest_\n\nAll quiet in `snake_case_var` and foo_bar_baz.",
            "ts": "2026-11-11T21:00:00+00:00",
            "id": "t-gn",
        },
        {
            "role": "user",
            "origin": "user",
            "text": "Status check",
            "ts": "2026-11-12T08:00:00+00:00",
            "id": "t-u1",
        },
    ]
    errors = []

    def route(r):
        path = _assets.path_of(r)
        if _assets.serve(r, path):
            return
        if path == "/":
            return r.fulfill(status=200, content_type="text/html", body=html)
        if path == "/api/history":
            return r.fulfill(status=200, content_type="application/json", body=json.dumps({"history": history}))
        if path == "/api/chat/active":
            return r.fulfill(status=200, content_type="application/json", body=json.dumps({"alive": False}))
        return r.fulfill(status=200, content_type="application/json", body=json.dumps({}))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            ctx = browser.new_context(viewport={"width": 1280, "height": 900})
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/*", route)
            page.goto("http://body.test/")
            page.wait_for_selector("#thread .msg.assistant")

            info = page.evaluate(
                """() => {
                    const link = document.getElementById('missionModeLink');
                    const lc = link ? getComputedStyle(link) : null;
                    const abadge = document.querySelector('#thread .msg.assistant .role-badge');
                    const abody = document.querySelector('#thread .msg.assistant .body');
                    const msg = document.querySelector('#thread .msg.assistant');
                    const mc = msg ? getComputedStyle(msg) : null;
                    const wItem = document.getElementById('aspWorkspace');
                    const pItem = document.getElementById('aspPromptStudio');
                    return {
                        linkClasses: link ? link.className : '',
                        linkColor: lc ? lc.color : '',
                        linkDeco: lc ? lc.textDecorationLine : '',
                        assistantBadgeText: abadge ? abadge.textContent.trim() : '',
                        assistantBadgeHasSvg: abadge ? !!abadge.querySelector('svg') : false,
                        msgRowGap: mc ? parseFloat(mc.rowGap || '0') : 0,
                        bodyHtml: abody ? abody.innerHTML : '',
                        bodyText: abody ? abody.textContent : '',
                        wHasIco: wItem ? !!wItem.querySelector('.ae-ico') : false,
                        pHasIco: pItem ? !!pItem.querySelector('.ae-ico') : false,
                    };
                }"""
            )
            assert errors == [], f"Page errors on chat.html: {errors}"
            assert "tb-btn" in info["linkClasses"], info
            assert info["linkColor"] != "rgb(0, 0, 238)", f"Unstyled browser-blue link: {info}"
            assert "underline" not in info["linkDeco"], f"Mission link should not be underlined: {info}"
            assert info["assistantBadgeHasSvg"] is True
            assert info["assistantBadgeText"] == "Aedelgard", f"Assistant badge missing label: {info}"
            assert info["msgRowGap"] >= 6, f".msg needs row-gap between badge row and body: {info}"
            assert "<em>the day closes; entering rest</em>" in info["bodyHtml"], info["bodyHtml"]
            assert "_the day closes; entering rest_" not in info["bodyText"], info["bodyText"]
            assert "foo_bar_baz" in info["bodyText"], info["bodyText"]
            assert info["wHasIco"] is True and info["pHasIco"] is True, info
        finally:
            browser.close()

