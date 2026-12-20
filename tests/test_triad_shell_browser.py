"""Real-Chromium Playwright acceptance suite for the Triad Shell (Mind · Memory · Knowledge)
and Zero-Frame-Switching Workspace on /chat."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from jinja2 import Template

import _assets

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]
CHAT_TPL = ROOT / "tower" / "templates" / "chat.html"


def test_triad_shell_pillars_zero_frame_switching_and_quiet_gear_in_chromium():
    src = CHAT_TPL.read_text(encoding="utf-8")
    assert 'id="triadTabs"' in src, "#triadTabs must be present in chat.html .keybar"
    for pillar in ("mind", "memory", "knowledge"):
        assert f'data-pillar="{pillar}"' in src, f"Missing data-pillar={pillar!r} in chat.html"

    html = Template(src).render(body_version="1.28.92-mind", shell_version="0.28.1",
                                signal_scripts=["signal-bar.js", "signal-skills.js"])
    errors: list[str] = []

    live_payload = {
        "ok": True,
        "mission_banner": {
            "heading": "next-ui",
            "state_label": "Active heading",
            "bearing": "Rationalize UI around Mind, Memory, and Knowledge.",
        },
        "decision": {
            "headline": "One decision. Then I continue.",
            "question": "Keep all core views in one persistent frame?",
            "cta_label": "Approve unified frame →",
            "options": [],
        },
        "agreement": {
            "outcome": "Zero frame switching across Mind, Memory, and Knowledge",
            "completion_checks": [{"label": "Memory", "detail": "153,459 drawers", "ok": True}],
            "execution": {"summary": "Brain & Worker Drone ready"},
        },
        "stepper": [
            {"num": 1, "label": "Triad top bar", "desc": "Mind · Memory · Knowledge", "active": True},
            {"num": 2, "label": "Pillar left rail", "desc": "Scoped doors per pillar", "active": True},
            {"num": 3, "label": "Quiet gear", "desc": "Versions tucked in settings", "active": True},
        ],
        "triad": {
            "prompt_studio": {
                "buckets": [
                    {
                        "id": "mind",
                        "label": "Mind",
                        "summary": "Core identity, constitution, and interiority",
                        "layers": [
                            {"id": "constitution", "title": "Constitution", "tokens": 1400, "required": True},
                            {
                                "id": "soul_md",
                                "title": "Persona",
                                "tokens": 1850,
                                "required": False,
                                "sacrifice_warning": "Switching the persona off (SOUL.md) removes its character to save tokens.",
                            },
                        ],
                    },
                    {
                        "id": "memory",
                        "label": "Memory",
                        "summary": "Palace wake-up, daily logs, and rolling history",
                        "layers": [
                            {"id": "palace_wakeup", "title": "Palace wake-up (L0/L1)", "tokens": 800, "required": False},
                            {"id": "daily_logs", "title": "Daily logs", "tokens": 2200, "required": False},
                        ],
                    },
                    {
                        "id": "knowledge",
                        "label": "Knowledge",
                        "summary": "Procedural skills, scars, and body truths",
                        "layers": [
                            {"id": "skills_index", "title": "Skills index", "tokens": 950, "required": False},
                            {"id": "scars_md", "title": "Scar tissue (S001–S006)", "tokens": 620, "required": False},
                        ],
                    },
                ]
            },
        },
    }

    embed_html = """<!doctype html>
<html>
<head><meta charset="utf-8"><link rel="stylesheet" href="/static/aedelgard-uniform.css"></head>
<body>
  <nav class="ae-uniform-nav" id="aeUniformNav"></nav>
  <main class="ae-uniform-page"><h1 id="embedTitle">Embedded Surface</h1></main>
  <script src="/static/aedelgard-nav.js"></script>
</body>
</html>"""

    def route(r):
        path = _assets.path_of(r)
        if _assets.serve(r, path):
            return
        if path in ("/", "/chat"):
            return r.fulfill(status=200, content_type="text/html", body=html)
        if path in ("/palace", "/backup", "/scars", "/media", "/manifest", "/fold", "/delta", "/drone/briefs", "/keys"):
            return r.fulfill(status=200, content_type="text/html", body=embed_html)
        if path in ("/api/next-ui/live", "/api/next-ui/hub"):
            return r.fulfill(status=200, content_type="application/json", body=json.dumps(live_payload))
        if path == "/api/history":
            return r.fulfill(status=200, content_type="application/json", body=json.dumps({"history": []}))
        if path == "/api/lodge":
            return r.fulfill(status=200, content_type="application/json", body=json.dumps({"skills": [
                {"slug": "drone-dispatch", "trigger": "Dispatch coding work to the worker drone.", "status": "active",
                 "benched": False, "in_prompt": True, "index_tokens": 12, "source": ""},
                {"slug": "mind-release", "trigger": "Route A mind release verification.", "status": "active",
                 "benched": False, "in_prompt": True, "index_tokens": 9, "source": ""}]}))
        return r.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True}))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/*", route)
            page.goto("http://body.test/chat")
            page.wait_for_selector("#triadTabs [data-pillar='mind']", state="visible", timeout=5000)

            # 1. Top-left chiseled clean: #triadTabs visible, #wsModeTabs hidden, version & statusLine tucked away
            assert page.locator("#triadTabs").is_visible() is True
            assert page.locator("#wsModeTabs").is_visible() is False
            assert page.locator("#aeAnchor .ae-ver").is_visible() is False
            assert page.locator("#aeAnchor #aeWordSub").is_visible() is False
            sl_box = page.locator("#statusLine").bounding_box()
            sl_op = page.evaluate("getComputedStyle(document.getElementById('statusLine')).opacity")
            assert (sl_box is None or sl_box["height"] <= 1) or sl_op == "0"

            # 2. Zero full-page link injection in #mayaSidebar (.ae-side-pages is gone)
            assert page.locator("#mayaSidebar .ae-side-pages").count() == 0
            assert page.locator("#mayaSidebar a.ae-uniform-link").count() == 0

            # 3. Pillar 1: Mind (active by default) -> shows only the 5 Mind doors
            visible_mind = page.evaluate(
                """() => [...document.querySelectorAll('#mayaSidebar button[data-door]')]
                    .filter(b => !b.hidden && getComputedStyle(b).display !== 'none')
                    .map(b => b.getAttribute('data-door'))"""
            )
            assert visible_mind == ["workspace", "mission", "persona", "prompt_studio", "connections"]

            # Clicking Prompt Studio under Mind shows Triad-grouped buckets, the persona among them
            page.locator("#mayaSidebar [data-door='prompt_studio']").click()
            page.wait_for_selector("#mayaViewPromptStudio .mwc-step", state="visible", timeout=5000)   # drawn once the body answers
            ps_text = page.locator("#mayaViewPromptStudio").inner_text()
            for token in ("Mind", "Memory", "Knowledge", "Persona", "Constitution"):
                assert token.lower() in ps_text.lower(), f"Expected {token!r} in Triad Prompt Studio"   # eyebrows are upper-cased by CSS

            # 4. Pillar 2: Memory -> filters left rail to [routines, palace, memory, backup],
            #    and clicking Palace mounts /palace?embed=1 in-place
            page.locator("#triadTabs [data-pillar='memory']").click()
            page.wait_for_selector("#mayaSidebar button[data-door='routines']", state="visible", timeout=5000)
            visible_memory = page.evaluate(
                """() => [...document.querySelectorAll('#mayaSidebar button[data-door]')]
                    .filter(b => !b.hidden && getComputedStyle(b).display !== 'none')
                    .map(b => b.getAttribute('data-door'))"""
            )
            assert visible_memory == ["routines", "palace", "memory", "backup"]
            assert page.url == "http://body.test/chat"
            page.locator("#mayaSidebar [data-door='palace']").click()
            page.wait_for_selector("#mayaWorkspaceCanvas iframe.maya-embed-frame", state="visible", timeout=5000)
            frame_src = page.locator("#mayaWorkspaceCanvas iframe.maya-embed-frame").get_attribute("src") or ""
            assert "/palace" in frame_src and "embed=1" in frame_src

            # 5. Pillar 3: Knowledge -> filters left rail to [skills, scars, media] and shows Skills in-place
            page.locator("#triadTabs [data-pillar='knowledge']").click()
            page.wait_for_selector("#mayaSidebar button[data-door='skills']", state="visible", timeout=5000)
            visible_knowledge = page.evaluate(
                """() => [...document.querySelectorAll('#mayaSidebar button[data-door]')]
                    .filter(b => !b.hidden && getComputedStyle(b).display !== 'none')
                    .map(b => b.getAttribute('data-door'))"""
            )
            assert visible_knowledge == ["skills", "scars", "media"]
            page.wait_for_selector("#mayaViewSkills .mi-skill")           # drawn once the body answers
            assert "Drone dispatch" in page.locator("#mayaWorkspaceCanvas").inner_text()   # the slug, read as words
            assert page.url == "http://body.test/chat"

            # Clicking Media under Knowledge mounts /media?embed=1 in-place without leaving /chat
            page.locator("#mayaSidebar [data-door='media']").click()
            page.wait_for_selector("#mayaWorkspaceCanvas iframe.maya-embed-frame", state="visible", timeout=5000)
            media_src = page.locator("#mayaWorkspaceCanvas iframe.maya-embed-frame").get_attribute("src") or ""
            assert "/media" in media_src and "embed=1" in media_src
            assert page.url == "http://body.test/chat"

            # 6. Neutral Settings cog (#aeGear) reveals version metadata inside #aeMenu
            page.locator("#aeGear").click()
            page.wait_for_selector("#aeMenu.show", state="visible", timeout=5000)
            menu_text = page.locator("#aeMenu").inner_text()
            assert "1.28.92-mind" in menu_text

            # 7. Embedded mode (?embed=1) hides .ae-uniform-nav so embedded surfaces never double the sidebar
            page.goto("http://body.test/palace?embed=1")
            page.wait_for_selector("#embedTitle", state="visible", timeout=5000)
            assert page.evaluate("document.body.classList.contains('ae-embedded')") is True
            assert page.locator(".ae-uniform-nav").is_visible() is False

            assert errors == [], f"Uncaught page errors: {errors}"
        finally:
            page.unroute("**/*")
            browser.close()
