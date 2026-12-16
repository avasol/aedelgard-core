"""Acceptance & real-Chromium browser tests for the True 2-Column MAYA Workspace UX on /chat and /workspace.

Verifies:
1. True 2-Column Layout on /chat (Navigation - MAYA concept.png + next_ui.png):
   - #mayaSidebar is full-height (top=0, height=window.innerHeight, left=0, width=220px).
   - #aeAnchor lives INSIDE #mayaSidebar at the top as a clean brand mark (border=0, not in .keybar,
     no .ae-chev, no role="button", no aria-expanded).
   - .keybar, .stage, #headingCanopy, and .chatcol start at x >= mayaSidebar.width (220px) with
     ZERO overlap between #mayaSidebar and the main workspace column.
   - Workspace Mode Tabs (#wsModeTabs: Conversation | Mission) live on the left side of .keybar.
2. Full-Canvas In-Place Switching on /chat (Zero Popup Modal Bounce):
   - Clicking [data-ws-mode="mission"] switches the main canvas in-place to #mayaWorkspaceCanvas
     showing CURRENT MISSION, YOUR DECISION, THE AGREEMENT, and progress stepper.
   - Clicking [data-ws-mode="conversation"] restores the Conversation view (.chatcol).
   - Clicking #mayaSidebar [data-door="your_mind"] renders the Mind page in-place (signal-mind.js:
     Identity & voice, Prompt, Skills, Lessons; no Dreams section), and its Prompt Studio button
     opens the 11-layer Prompt Studio in-place.
   - Clicking #mayaSidebar [data-door="evidence"] renders Living Inheritance & Evidence Index in-place.
   - Clicking #mayaSidebar [data-door="connections"] renders Brain, Worker Drone, Channel Lease, and Keys in-place.
   - Clicking #mayaSidebar [data-door="settings_help"] renders Livery Skins, Request Inspector, and Status in-place.
   - Clicking #mayaSidebar [data-door="memory"] opens the Memory Palace docked to the right of #mayaSidebar
     (x >= mayaSidebar.width).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from flask import Flask
from jinja2 import Template

import _assets

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]
CHAT_TPL = ROOT / "tower" / "templates" / "chat.html"
TEMPLATE_DIR = ROOT / "tower" / "templates"
STATIC_DIR = ROOT / "tower" / "static"


def test_chat_true_two_column_maya_layout_and_in_place_canvas_in_chromium():
    src = CHAT_TPL.read_text(encoding="utf-8")
    assert 'id="aeUniformNav"' not in src, "Legacy #aeUniformNav must be removed from chat.html"
    assert 'class="ae-chev"' not in src, "Dropdown chevron .ae-chev must be removed from #aeAnchor"
    assert 'id="mayaSidebar"' in src, "Unified #mayaSidebar must be present in chat.html"
    assert 'id="mayaWorkspaceCanvas"' in src, "Full-bleed #mayaWorkspaceCanvas must be present in chat.html"
    assert 'id="wsModeTabs"' in src, "Contextual #wsModeTabs (Conversation | Mission) must be in .keybar"

    html = Template(src).render(body_version="1.28.87-mind", shell_version="0.28.1",
                                signal_scripts=["signal-bar.js", "signal-mind.js"])
    errors: list[str] = []

    live_payload = {
        "ok": True,
        "mission_banner": {
            "heading": "next-ui",
            "state_label": "Active heading",
            "bearing": "Unify and track every UI improvement across Tower and the MAYA Workspace.",
        },
        "context_cards": [
            {"title": "Corridor (next_ui)", "detail": "Scoped to active palace corridor"},
            {"title": "Memory (151,695 drawers)", "detail": "Palace healthy · read-only SQLite fast path"},
            {"title": "Capabilities (33 tools)", "detail": "All 33 tools indexed and permissioned"},
        ],
        "decision": {
            "headline": "One decision. Then I continue.",
            "question": "How should the workspace handle Conversation and Mission transitions?",
            "cta_label": "Approve unified workspace →",
            "options": [
                {
                    "id": "preserve",
                    "label": "Switch in-place inside the main canvas",
                    "badge": "Recommended",
                    "summary": "Zero page reloads; Conversation and Mission share the same workspace frame.",
                    "recommended": True,
                },
                {
                    "id": "separate",
                    "label": "Keep separate pages",
                    "badge": "",
                    "summary": "Navigate between /chat and /workspace via full page loads.",
                    "recommended": False,
                },
            ],
        },
        "agreement": {
            "outcome": "All readiness checks and visual geometry verified in real Chromium",
            "completion_checks": [
                {"label": "Memory", "detail": "151,695 drawers linked", "ok": True},
                {"label": "Dreams", "detail": "Reflection loop healthy", "ok": True},
                {"label": "Tools", "detail": "33 tools available", "ok": True},
                {"label": "Disk", "detail": "69% used (29 GB free)", "ok": True},
            ],
            "execution": {
                "summary": "Brain: Claude Sonnet 5.5 · Worker drone: nvidia/Nemotron-3-Ultra-550b-a55b",
            },
        },
        "stepper": [
            {"num": 1, "label": "Repository inspected", "desc": "Layout and stylesheet contracts analyzed.", "active": True},
            {"num": 2, "label": "Baseline checks complete", "desc": "Full 2-column geometry verified.", "active": True},
            {"num": 3, "label": "Workspace unified", "desc": "All 6 MAYA doors active in-place.", "active": True},
        ],
        "your_mind": {
            "cards": [
                {"id": "identity_voice", "title": "Identity & voice", "summary": "Who your mind is, how it speaks, and the principles it holds", "items": ["Galadriel — Lady of Light & Logic", "SOUL.md active"]},
                {"id": "prompt_manager", "title": "Prompt manager", "summary": "Inspect and control every piece of context sent to the model", "items": ["11 layered components", "Constitution required"]},
                {"id": "skills", "title": "Skills", "summary": "Reusable capabilities and procedures your mind has learned", "items": ["30 active playbooks", "drone-dispatch v2.2"]},
                {"id": "lessons", "title": "Lessons", "summary": "Hard-won rules from past mistakes that guard future work", "items": ["6/12 active scars", "S001–S006 enforced"]},
            ]
        },
        "connections": {
            "brain": {"model": "Claude Sonnet 5.5", "status": "connected"},
            "drone": {"model": "nvidia/Nemotron-3-Ultra-550b-a55b", "status": "qualified"},
            "lease": {"summary": "Ready for your move"},
            "surfaces": [
                {"title": "Keys & Providers", "href": "/keys", "summary": "Manage API keys in your local keyring"},
                {"title": "Backups & Vault", "href": "/backup", "summary": "Encrypted .aedm mind snapshots"},
            ],
        },
        "settings_help": {
            "inspector": {"note": "Request inspector ready to capture next turn"},
            "manifest_count": 12,
        },
        "evidence": [
            {"id": "ev-1", "kind": "check", "title": "Readiness & Palace SQLite fast-path", "summary": "151,695 drawers verified in <1ms"},
            {"id": "ev-2", "kind": "corridor", "title": "Active corridor: next-ui", "summary": "Scoped to Next UI & Clear Workspace"},
        ],
    }

    def route(r):
        path = _assets.path_of(r)
        if _assets.serve(r, path):
            return
        if path in ("/", "/chat"):
            return r.fulfill(status=200, content_type="text/html", body=html)
        if path == "/api/history":
            return r.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({
                    "history": [
                        {
                            "role": "user",
                            "origin": "user",
                            "text": "Show me the unified MAYA workspace.",
                            "ts": "2026-11-14T10:00:00+00:00",
                            "id": "m1",
                        },
                        {
                            "role": "assistant",
                            "origin": "mind",
                            "text": "The two-column MAYA workspace is active: full-height navigation rail on the left, contextual workspace on the right.",
                            "ts": "2026-11-14T10:00:05+00:00",
                            "id": "m2",
                            "turn": "t-1",
                            "display_body": "The two-column MAYA workspace is active: full-height navigation rail on the left, contextual workspace on the right.",
                        },
                    ]
                }),
            )
        if path == "/api/mission/canopy":
            return r.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({
                    "ok": True,
                    "heading": {"name": "next-ui", "is_open": True, "bearing": "Unified MAYA Workspace"},
                    "as_it_stands": {
                        "readiness": {"ready": True, "summary": "memory, dreams, tools and disk ready"},
                        "whose_move": {"state": "ready", "summary": "Nothing waiting"},
                        "brain": "Claude Sonnet 5.5",
                        "drone": "Nemotron-3-Ultra",
                        "scars_summary": "6/12 active scars",
                    },
                    "events": [],
                }),
            )
        if path in ("/api/next-ui/live", "/api/next-ui/hub"):
            return r.fulfill(status=200, content_type="application/json", body=json.dumps(live_payload))
        return r.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True}))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/*", route)
            page.goto("http://body.test/chat")
            page.wait_for_selector("#thread .msg.assistant")
            page.wait_for_timeout(300)

            # 1. Verify true 2-column geometry: #mayaSidebar is full-height (0..900px, width=220px),
            # #aeAnchor is inside #mayaSidebar (NOT in .keybar), and .keybar / #headingCanopy / .stage
            # start at x >= 220px (zero overlap!).
            geom = page.evaluate(
                """() => {
                    const vw = window.innerWidth;
                    const vh = window.innerHeight;
                    const sb = document.getElementById('mayaSidebar').getBoundingClientRect();
                    const anchor = document.getElementById('aeAnchor');
                    const anchorRect = anchor.getBoundingClientRect();
                    const anchorStyle = getComputedStyle(anchor);
                    const kb = document.querySelector('.keybar').getBoundingClientRect();
                    const st = document.getElementById('stage').getBoundingClientRect();
                    const canopy = document.getElementById('statusLine').getBoundingClientRect();
                    const msg = document.querySelector('#thread .msg').getBoundingClientRect();
                    return {
                        vw, vh,
                        sb: {x: sb.x, y: sb.y, width: sb.width, height: sb.height},
                        anchorInSidebar: document.getElementById('mayaSidebar').contains(anchor),
                        anchorInKeybar: document.querySelector('.keybar').contains(anchor),
                        anchorBorderTop: anchorStyle.borderTopWidth,
                        kb: {x: kb.x, y: kb.y, width: kb.width},
                        st: {x: st.x, y: st.y, width: st.width},
                        canopy: {x: canopy.x, y: canopy.y, width: canopy.width},
                        msg: {width: msg.width, leftInMain: msg.left - sb.width, rightInMain: vw - msg.right}
                    };
                }"""
            )
            assert geom["sb"]["x"] == 0 and geom["sb"]["y"] == 0, f"Sidebar must start at (0,0), got {geom['sb']}"
            assert geom["sb"]["height"] == 900, f"Sidebar must be full height (900px), got {geom['sb']}"
            assert 210 <= geom["sb"]["width"] <= 230, f"Sidebar width should be ~220px, got {geom['sb']}"
            assert geom["anchorInSidebar"] is True, "#aeAnchor must live at the top of #mayaSidebar"
            assert geom["anchorInKeybar"] is False, "#aeAnchor must not sit inside .keybar"
            assert geom["anchorBorderTop"] == "0px", f"#aeAnchor must not have a button border, got {geom['anchorBorderTop']}"
            assert geom["kb"]["x"] >= geom["sb"]["width"] - 1, f".keybar overlaps #mayaSidebar: {geom['kb']} vs {geom['sb']}"
            assert geom["st"]["x"] >= geom["sb"]["width"] - 1, f"#stage overlaps #mayaSidebar: {geom['st']} vs {geom['sb']}"
            assert geom["canopy"]["x"] >= geom["sb"]["width"] - 1, f"#headingCanopy overlaps #mayaSidebar: {geom['canopy']} vs {geom['sb']}"
            assert 1112 <= geom["msg"]["width"] <= 1120
            assert abs(geom["msg"]["leftInMain"] - geom["msg"]["rightInMain"]) <= 2

            # 2. Switch to Mission door in-place inside the main canvas (under Mind pillar)
            page.locator("#mayaSidebar [data-door='mission']").click()
            page.wait_for_timeout(200)
            canvas = page.locator("#mayaWorkspaceCanvas")
            assert canvas.is_visible()
            # The notes lead; the mission contract folds below them until opened.
            page.locator("#missionContract summary").click()
            canvas_text = canvas.inner_text()
            assert "CURRENT MISSION" in canvas_text
            assert "YOUR DECISION" in canvas_text
            assert "THE AGREEMENT" in canvas_text

            # 3. Click 'Identity & Soul' (your_mind) in #mayaSidebar -> renders the Mind page in-place
            page.locator("#mayaSidebar [data-door='your_mind']").click()
            page.wait_for_selector("#mind-identity .mi-quote")
            assert canvas.is_visible()
            titles = page.evaluate("[...document.querySelectorAll('#mayaViewYourMind .mi-title')].map(e => e.textContent)")
            assert titles == ["Identity & voice", "Prompt", "Skills", "Lessons", "Files"], titles
            assert "Who your mind is, how it speaks" in page.locator("#mind-identity").inner_text()
            assert page.locator("#mind-moved").count() == 0   # Steward & Dreamer switched off: no pointer to them

            # The Mind page's Prompt Studio button opens Prompt Studio in-place
            page.locator("#mayaWorkspaceCanvas [data-open-view='viewPromptStudio']").click()
            page.wait_for_timeout(150)
            # without the prompt manager script the door lists the layers and says sizes are not shown
            assert "Prompt Studio" in canvas.inner_text() and "sizes are not shown" in canvas.inner_text()

            # 4. Switch to Knowledge pillar and click 'Evidence & Ledger' -> renders Living Inheritance in-place
            page.locator("#triadTabs [data-pillar='knowledge']").click()
            page.wait_for_timeout(120)
            page.locator("#mayaSidebar [data-door='evidence']").click()
            page.wait_for_timeout(150)
            assert "living inheritance" in canvas.inner_text().lower()   # the eyebrow is upper-cased by CSS

            # 5. Switch to Mind pillar and click 'Brain & Drone' (connections) -> renders in-place
            page.locator("#triadTabs [data-pillar='mind']").click()
            page.wait_for_timeout(120)
            page.locator("#mayaSidebar [data-door='connections']").click()
            page.wait_for_timeout(150)
            assert "worker drone" in canvas.inner_text().lower()         # the eyebrow is upper-cased by CSS

            # 6. Open Settings via #aeGear / settings_help -> renders Livery Skin & Request Inspector in-place
            page.evaluate("document.querySelector('#mayaSidebar [data-door=settings_help]').click()")
            page.wait_for_timeout(150)
            # the liveries come from the body (/api/next-ui/livery), never from the script
            assert "livery" in canvas.inner_text().lower() and "request inspector" in canvas.inner_text().lower()

            # 7. Switch to Memory pillar and click 'Timeline & Recall' (memory) -> opens #memOvl docked right of #mayaSidebar
            page.locator("#triadTabs [data-pillar='memory']").click()
            page.wait_for_timeout(120)
            page.locator("#mayaSidebar [data-door='memory']").click()
            page.wait_for_timeout(150)
            mem_ovl = page.locator("#memOvl")
            assert "open" in (mem_ovl.get_attribute("class") or "")
            mem_box = mem_ovl.bounding_box()
            assert mem_box is not None and mem_box["x"] >= geom["sb"]["width"] - 1

            # 8. Switch back to Mind pillar -> returns cleanly to Conversation
            page.locator("#triadTabs [data-pillar='mind']").click()
            page.wait_for_timeout(150)
            assert "open" not in (mem_ovl.get_attribute("class") or "")
            assert page.locator(".chatcol").is_visible()

            assert errors == [], f"Uncaught page errors: {errors}"
        finally:
            browser.close()


def test_chat_template_maya_unification_contract():
    src = CHAT_TPL.read_text(encoding="utf-8")
    assert 'id="aeUniformNav"' not in src
    assert 'class="ae-chev"' not in src
    assert '<div class="ae-anchor" id="aeAnchor">' in src
    assert "$aeAnchor.setAttribute('aria-expanded'" not in src
    assert "$aeAnchor.addEventListener('click'" not in src
    assert 'id="mayaSidebar"' in src
    assert 'id="mayaWorkspaceCanvas"' in src
    assert 'id="wsModeTabs"' in src
    for door in ("workspace", "evidence", "memory", "your_mind", "connections", "settings_help"):
        assert f'data-door="{door}"' in src
    assert "{#mayaSidebar" not in src, "Avoid Jinja2 comment token {#mayaSidebar"
    html = Template(src).render(body_version="1.28.87-mind", shell_version="0.28.1")
    assert "mayaWorkspaceCanvas" in html
    assert 1600 <= len(src.splitlines()) <= 4550
    css = (STATIC_DIR / "aedelgard-uniform.css").read_text(encoding="utf-8")
    assert "body.maya-shell .keybar" in css
    assert ".maya-ws-canvas" in css
    assert ".mwc-mind-grid" not in css, "the five-card grid is retired; the Mind page is signal-mind.js"
    js = (STATIC_DIR / "aedelgard-nav.js").read_text(encoding="utf-8")
    for view_id in ("mayaViewMission", "mayaViewYourMind", "mayaViewPromptStudio", "mayaViewEvidence", "mayaViewConnections", "mayaViewSettings"):
        assert view_id in js, f"Missing {view_id} in aedelgard-nav.js"


def test_maya_shell_css_contract():
    css = (STATIC_DIR / "aedelgard-uniform.css").read_text(encoding="utf-8")
    for token in ("--bg", "--panel", "--ink", "--amber", "--line", "--mono", "--sans"):
        assert token in css
    for cls in (
        "body.maya-shell",
        "body.maya-shell #mayaSidebar",
        "body.maya-shell #mayaSidebar #aeAnchor",
        "body.maya-shell .keybar",
        "body.maya-shell .mem-ovl",
        ".ws-mode-tabs",
        ".ws-mode-tab",
        ".maya-ws-canvas",
        ".mwc-wrap",
        ".mwc-card",
        ".mwc-grid-2",
        ".mwc-grid-3",
        ".mwc-step",
    ):
        assert cls in css, f"Missing CSS rule {cls!r} in aedelgard-uniform.css"


def test_maya_shell_nav_js_contract():
    js = (STATIC_DIR / "aedelgard-nav.js").read_text(encoding="utf-8")
    assert "AedelgardUniformNav" in js
    assert "initMayaShell" in js
    for token in (
        "mayaViewMission",
        "mayaViewYourMind",
        "mayaViewPromptStudio",
        "mayaViewEvidence",
        "mayaViewConnections",
        "mayaViewSettings",
        "Current mission",
        "Your decision",
        "The agreement",
        "Living Inheritance",
        "Worker drone",
    ):
        assert token in js, f"Missing {token!r} in aedelgard-nav.js"
    # The doors draw what the body reports. No stand-in value may be typed into the script.
    for stand_in in ("gemini-4-argon", "Nemotron", "151,695", "1400", "1850", "Galadriel", "Obsidian Gold", "Dreams"):
        assert stand_in not in js, f"Typed-in value {stand_in!r} is back in aedelgard-nav.js"


def test_chat_html_maya_structure_contract():
    src = CHAT_TPL.read_text(encoding="utf-8")
    assert 'id="aeUniformNav"' not in src
    assert 'class="ae-chev"' not in src
    assert '<body class="maya-shell">' in src
    assert '<aside id="mayaSidebar"' in src
    assert '<div class="ae-anchor" id="aeAnchor">' in src
    assert src.index('id="mayaSidebar"') < src.index('id="aeAnchor"') < src.index('class="keybar"')
    assert "$aeAnchor.setAttribute('aria-expanded'" not in src
    assert "$aeAnchor.addEventListener('click'" not in src
    assert 'id="mayaWorkspaceCanvas"' in src
    assert 'id="wsModeTabs"' in src
    assert 'data-ws-mode="conversation"' in src
    assert 'data-ws-mode="mission"' in src
    assert '<script src="/static/aedelgard-nav.js"></script>' in src
    assert 'id="mayaHubOvl"' not in src
    assert "top:76px" not in src
    for door in ("workspace", "evidence", "memory", "your_mind", "connections", "settings_help"):
        assert f'data-door="{door}"' in src
    assert "{#mayaSidebar" not in src
    html = Template(src).render(body_version="1.28.87-mind", shell_version="0.28.1")
    assert "mayaWorkspaceCanvas" in html
    assert 1600 <= len(src.splitlines()) <= 4550


def test_three_visual_bugs_soul_clamp_header_clean_and_toast_collapse_in_chromium(tmp_path):
    """Verifies the 3 visual bugs caught in live 1440x900 screenshot inspection:
    1. Your mind Identity & voice card clamps long SOUL.md summaries (<= 220 chars in workspace_live
       and the Mind page shows at most 280 characters of it, so Identity & voice stays a short card
       and the Prompt section still starts above the fold).
    2. Clean contextual header: #missionModeLink is hidden in body.maya-shell, #wsModeTabs is visible
       on the Workspace door and hidden when switching to Your mind / Evidence / Connections / Settings & help,
       and restored when clicking Workspace again.
    3. Keyring / malfunction notices with identical titles collapse into a single toast banner (showing
       (+N older) and dismissing all grouped notices on click) instead of stacking 4+ banners down the right column.
    """
    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from harness.workspace_live import _build_your_mind

    # 1a. Backend _build_your_mind clamps huge SOUL.md text in summary
    cfg = tmp_path / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    huge_soul = "# SOUL.md\n\n" + ("Ancient wisdom meets bleeding-edge tech in the digital realm. " * 80)
    (cfg / "SOUL.md").write_text(huge_soul, encoding="utf-8")
    ym_data = _build_your_mind(tmp_path)
    id_card = ym_data["cards"][0]
    assert id_card["title"] == "Identity & voice"
    assert len(id_card["summary"]) <= 220
    assert len(id_card["items"]) <= 4
    assert all(len(it) <= 100 for it in id_card["items"])

    # 1b, 2, 3 in real headless Chromium at 1440x900
    html = Template(CHAT_TPL.read_text(encoding="utf-8")).render(
        body_version="1.28.88-mind", shell_version="0.28.1", signal_scripts=["signal-bar.js", "signal-mind.js"]
    )
    dismissed_ids: list[str] = []

    live_payload = {
        "ok": True,
        "your_mind": {
            "cards": [
                {
                    "id": "identity_voice",
                    "title": "Identity & voice",
                    "summary": huge_soul,
                    "items": [huge_soul, "Line 2", "Line 3", "Line 4", "Line 5", "Line 6"],
                },
                {"id": "prompt_manager", "title": "Prompt manager", "summary": "11 layered components", "items": ["1. Constitution", "2. Identity"]},
                {"id": "skills", "title": "Skills", "summary": "30 skill modules", "items": ["a", "b", "c", "d", "e", "f", "g"]},
                {"id": "lessons", "title": "Lessons", "summary": "6 lesson records", "items": ["S001", "S002", "S003", "S004", "S005", "S006"]},
            ]
        },
    }

    notices_payload = {
        "notices": [
            {"id": "111111111111", "kind": "malfunction", "title": "The keyring this body boots on has changed", "text": "Fingerprint a -> b."},
            {"id": "222222222222", "kind": "malfunction", "title": "The keyring this body boots on has changed", "text": "Fingerprint b -> c."},
            {"id": "333333333333", "kind": "malfunction", "title": "The keyring this body boots on has changed", "text": "Fingerprint c -> d."},
            {"id": "444444444444", "kind": "malfunction", "title": "The keyring this body boots on has changed", "text": "Fingerprint d -> e."},
        ]
    }

    def route(r):
        path = _assets.path_of(r)
        if _assets.serve(r, path):
            return
        if path in ("/", "/chat"):
            return r.fulfill(status=200, content_type="text/html", body=html)
        if path == "/api/notices":
            return r.fulfill(status=200, content_type="application/json", body=json.dumps(notices_payload))
        if path.startswith("/api/notices/") and path.endswith("/dismiss"):
            nid = path.split("/api/notices/", 1)[1].split("/dismiss", 1)[0]
            dismissed_ids.append(nid)
            return r.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True}))
        if path in ("/api/next-ui/live", "/api/next-ui/hub"):
            return r.fulfill(status=200, content_type="application/json", body=json.dumps(live_payload))
        if path == "/api/history":
            return r.fulfill(status=200, content_type="application/json", body=json.dumps({"history": []}))
        return r.fulfill(status=200, content_type="application/json", body="{}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            page = ctx.new_page()
            page.route("**/*", route)
            page.goto("http://body.test/chat")
            page.wait_for_timeout(450)

            # Bug 2a: #missionModeLink and legacy #wsModeTabs are hidden; #triadTabs is visible
            assert page.locator("#missionModeLink").is_visible() is False
            assert page.locator("#triadTabs").is_visible() is True
            assert page.locator("#wsModeTabs").is_visible() is False

            # Bug 3: 4 keyring notices with the same title collapse into 1 visible notice bubble
            notice_bubbles = page.locator("#bubbles .bubble.notice")
            assert notice_bubbles.count() == 1
            b_text = notice_bubbles.first.inner_text()
            assert "The keyring this body boots on has changed" in b_text
            assert "+3" in b_text or "4" in b_text
            notice_bubbles.first.click()
            page.wait_for_timeout(350)
            assert notice_bubbles.count() == 0
            assert sorted(dismissed_ids) == ["111111111111", "222222222222", "333333333333", "444444444444"]

            # Bug 1 & Bug 2b: Switch to Your mind door -> #wsModeTabs hides, and a huge soul stays a short card
            page.locator("#mayaSidebar [data-door='your_mind']").click()
            page.wait_for_selector("#mind-identity .mi-quote")
            assert page.locator("#wsModeTabs").is_visible() is False

            assert page.locator("#mayaViewYourMind .mi-sec").count() == 5
            assert len(page.locator("#mind-identity .mi-quote").inner_text()) <= 280
            hero = page.locator("#mind-identity").bounding_box()
            assert hero["height"] <= 260, f"Identity & voice is {hero['height']}px tall: the soul was not clamped"
            assert page.locator("#mind-prompt").bounding_box()["y"] < 900, "the soul pushed Prompt below the fold"

            # Switching back to Workspace keeps #triadTabs visible and restores .chatcol
            page.locator("#mayaSidebar [data-door='workspace']").click()
            page.wait_for_timeout(150)
            assert page.locator("#triadTabs").is_visible() is True
            assert page.locator(".chatcol").is_visible() is True
        finally:
            browser.close()


def test_workspace_live_soul_clamp_contract(tmp_path):
    import sys
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from harness.workspace_live import _build_your_mind

    cfg = tmp_path / "config"
    cfg.mkdir(parents=True, exist_ok=True)
    huge_soul = "# SOUL.md\n\n" + ("Ancient wisdom meets bleeding-edge tech in the digital realm. " * 80)
    (cfg / "SOUL.md").write_text(huge_soul, encoding="utf-8")
    ym_data = _build_your_mind(tmp_path)
    id_card = ym_data["cards"][0]
    assert id_card["title"] == "Identity & voice"
    assert len(id_card["summary"]) <= 220
    assert len(id_card["items"]) <= 4
    assert all(len(it) <= 100 for it in id_card["items"])


def test_nav_js_ws_tabs_visibility_and_card_clamp_contract():
    js = (STATIC_DIR / "aedelgard-nav.js").read_text(encoding="utf-8")
    assert 'wsModeTabs.style.display = "none"' in js or "wsModeTabs.hidden = true" in js
    assert 'wsModeTabs.style.display = ""' in js or "wsModeTabs.hidden = false" in js
    # the soul's words are clamped where they are drawn now: the Mind page (signal-mind.js)
    mind = (STATIC_DIR / "signal-mind.js").read_text(encoding="utf-8")
    assert "clamp(lines[0], 280)" in mind
    assert "lines.slice(1, 4)" in mind
    assert "mayaViewYourMind()" not in js, "the five-card grid is back in aedelgard-nav.js"


def test_chat_html_notice_collapse_and_mission_link_hide_contract():
    src = CHAT_TPL.read_text(encoding="utf-8")
    assert "body.maya-shell #missionModeLink" in src
    assert "fetch('/api/notices')" in src
    notice_block = src.split("fetch('/api/notices')", 1)[1][:1500]
    assert "ttl:0" in notice_block
    assert "/dismiss" in notice_block
    assert "older" in notice_block
    assert 1600 <= len(src.splitlines()) <= 4550
