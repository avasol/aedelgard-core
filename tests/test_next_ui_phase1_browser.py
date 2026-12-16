"""Next UI Phase 1 — Layout Pass 2 & Style Consolidation (docs/SPEC_next_ui_phase1.md).

Covers B3 (centered 852px column + folded-by-default 300px right cockpit),
B4 (legacy 27x27 .av gutter removed; uniform compact role-badge),
B5 (:root layout/spacing tokens in aedelgard-chat.css as single source of truth),
and B6 (chat.html 3 <style> blocks consolidated into 1, shared CSS in sheet).
"""
import json
import re
from pathlib import Path

import pytest
from jinja2 import Template

import _assets

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SHEET = ROOT / "tower" / "static" / "aedelgard-chat.css"
CHAT = ROOT / "tower" / "templates" / "chat.html"
TS = "2026-11-11T12:00:00+00:00"
STATUS = {
    "heading": "aedelgard",
    "model": "claude-x",
    "model_source": "measured",
    "context_tokens": 63525,
    "context_window": 1000000,
}
MODEL = {
    "provider": "anthropic",
    "current": "claude-x",
    "models": [{"id": "claude-x", "label": "Claude X", "provider": "anthropic"}],
    "catalogue": {},
}
DRONE = {
    "selected": {"id": "flash", "model": "drone-flash"},
    "running": 0,
    "waiting": 0,
    "qualified": True,
    "keyed": True,
}
LEVEL = {
    "level": "medium",
    "budget": 4096,
    "levels": ["off", "low", "medium"],
    "source": "unknown",
}


def _history():
    return [
        {
            "role": "user",
            "origin": "user",
            "text": "How is the garden today?",
            "ts": TS,
            "id": "j1",
        },
        {
            "role": "assistant",
            "origin": "mind",
            "text": "The roses are open.",
            "ts": TS,
            "id": "j2",
            "turn": "t-1",
            "display_body": "The roses are open.",
            "status": STATUS,
        },
        {
            "role": "user",
            "origin": "system",
            "text": "[SYSTEM:WAKE:TEST] resume",
            "ts": TS,
            "id": "j3",
        },
        {
            "role": "assistant",
            "origin": "mind",
            "text": "Resumed.",
            "ts": TS,
            "id": "j4",
            "turn": "t-2",
            "display_body": "Resumed.",
            "status": STATUS,
        },
    ]


def _run(fn, width=1120, height=1404):
    html = Template(CHAT.read_text(encoding="utf-8")).render(
        body_version="t", shell_version=""
    )
    hist = _history()
    errors = []

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path == "/":
            return r.fulfill(content_type="text/html", body=html)
        if path == "/api/history":
            payload = {"history": hist}
        elif path == "/api/model":
            payload = MODEL
        elif path == "/api/drone":
            payload = DRONE
        elif path == "/api/drone/tide":
            payload = {"at_work": 0, "stalled": 0, "groups": []}
        elif path == "/api/thinking/level":
            payload = LEVEL
        elif path == "/api/thinking":
            payload = {"on": True}
        elif path == "/api/cascade/summary":
            payload = {"counts": {"t-1": 3}}
        elif path == "/api/chat/active":
            payload = {"alive": False}
        else:
            payload = {}
        return r.fulfill(content_type="application/json", body=json.dumps(payload))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            ctx = browser.new_context(
                viewport={"width": width, "height": height},
                timezone_id="Europe/Stockholm",
            )
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.add_init_script(
                "window.streams=[];window.EventSource=class{constructor(u){this.url=u;"
                "this.readyState=1;streams.push(this);}close(){this.readyState=2;}};"
                "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;"
            )
            page.route("**/*", route)
            page.goto("http://body.test/")
            page.wait_for_timeout(900)
            return fn(page), errors
        finally:
            browser.close()


# ── T1: Shared sheet (tower/static/aedelgard-chat.css) contracts ──────────


def test_sheet_declares_layout_and_spacing_token_scale():
    """T1.1 (B5): :root in aedelgard-chat.css owns the layout & spacing token block."""
    css = SHEET.read_text(encoding="utf-8")
    m = re.search(r":root\s*\{([^}]*)\}", css)
    assert m, "missing :root block in aedelgard-chat.css"
    root_vars = m.group(1)
    expected = {
        "--col-max": "1160px",
        "--col-pad": "22px",
        "--card-gap": "22px",
        "--card-pad": "18px",
        "--card-radius": "12px",
        "--body-lh": "1.8",
    }
    for token, val in expected.items():
        assert re.search(
            rf"{re.escape(token)}\s*:\s*{re.escape(val)}\b", root_vars
        ), f"missing or wrong token {token}: {val} in :root ({root_vars})"


def test_sheet_owns_grid_card_and_compact_inline_avatar():
    """T1.2 + T1.3 (B3, B4): .thread uses --col-max, .msg is grid, .av has no 27x27 gutter."""
    css = SHEET.read_text(encoding="utf-8")
    assert "var(--col-max" in css, ".thread/.crow must reference var(--col-max)"
    msg_match = re.search(r"\.msg\s*\{([^}]*)\}", css)
    assert msg_match, "missing .msg rule in aedelgard-chat.css"
    msg_body = msg_match.group(1)
    assert "display:grid" in msg_body.replace(" ", ""), (
        f".msg in shared sheet must be display:grid, got: {msg_body}"
    )
    av_match = re.search(r"\.av\s*\{([^}]*)\}", css)
    assert av_match, "missing .av rule in aedelgard-chat.css"
    av_body = av_match.group(1).replace(" ", "")
    assert "width:27px" not in av_body and "height:27px" not in av_body, (
        f".av in shared sheet still carries legacy 27x27 box: {av_body}"
    )


def test_sheet_collapses_folded_cachepanel_to_zero_width():
    """T1.4 + T1.5 (B3, B6): .cachepanel.folded collapses .helm and shared classes live in sheet."""
    css = SHEET.read_text(encoding="utf-8")
    assert re.search(r"\.cachepanel\.folded\s+\.helm\s*\{[^}]*display\s*:\s*none", css), (
        "aedelgard-chat.css must hide .helm inside .cachepanel.folded so the 44px rail collapses"
    )
    for sel in (".role-badge", ".msg-ts", ".msg-more", ".msg-menu", ".crow", "#scroll"):
        assert sel in css, f"shared selector {sel} missing from aedelgard-chat.css"


# ── T2: Template hygiene & Real-Chromium geometry (tower/templates/chat.html) ──


def test_layout_chat_html_has_single_style_block_and_no_shadowing_overrides():
    """T2.1 + T2.2 (B5, B6): chat.html has 1 <style> block, starts folded, and doesn't shadow sheet."""
    src = CHAT.read_text(encoding="utf-8")
    assert src.count("<style>") == 1 and src.count("</style>") == 1, (
        f"chat.html must have exactly 1 <style> block, found {src.count('<style>')} open / {src.count('</style>')} close"
    )
    assert '<aside class="cachepanel" id="cachepanel">' in src
    panel_js = (CHAT.parent.parent / "static" / "chat-cache-panel.js").read_text(encoding="utf-8")
    assert "localStorage.getItem('ae_helm_fold')!=='0'" in (src + panel_js).replace(" ", ""), (
        "cachepanel must fold by default unless ae_helm_fold === '0'"
    )
    style_block = src[src.index("<style>"):src.index("</style>")]
    for forbidden in (".cachepanel{", ".msg{", ".crow{", ".cwrap{"):
        assert forbidden not in style_block.replace(" ", ""), (
            f"chat.html inline <style> still shadows {forbidden} instead of letting aedelgard-chat.css own it"
        )
    line_count = len(src.splitlines())
    assert 1600 <= line_count <= 4550, (
        f"chat.html line count expected in 1600..4550 after CSS consolidation, got {line_count}"
    )


def test_layout_centered_852px_column_at_1120_and_1280_viewports():
    """T1.2 + T2.1 (B3): At 1120x1404 and 1280x900, cachepanel is 0px and cards/composer are 852px centered."""
    probe_js = """() => {
        const vw = window.innerWidth;
        const sb = document.getElementById('mayaSidebar');
        const sbWidth = sb ? sb.getBoundingClientRect().width : 0;
        const cp = document.getElementById('cachepanel').getBoundingClientRect();
        const cc = document.querySelector('.chatcol').getBoundingClientRect();
        const crow = document.querySelector('.crow').getBoundingClientRect();
        const cards = Array.from(document.querySelectorAll('.msg')).map(m => {
            const r = m.getBoundingClientRect();
            return {cls: m.className, left: r.left, right: r.right, width: r.width};
        });
        return {vw, sbWidth, cpWidth: cp.width, ccWidth: cc.width, crow: {left: crow.left, right: crow.right, width: crow.width}, cards};
    }"""
    for vw, vh in ((1120, 1404), (1280, 900), (1600, 900)):
        data, errors = _run(lambda p: p.evaluate(probe_js), width=vw, height=vh)
        assert errors == [], errors
        sb_w = data["sbWidth"]
        assert data["cpWidth"] == 0, f"cachepanel should be 0px wide on default load at {vw}px, got {data['cpWidth']}"
        assert abs(data["ccWidth"] - (vw - sb_w)) <= 2, f"chatcol should span main column ({vw - sb_w}px), got {data['ccWidth']}"
        expected_w = min(1160, data["ccWidth"]) - 44
        for c in data["cards"]:
            assert abs(c["width"] - expected_w) <= 6, (
                f"card width at {vw}px should be ~{expected_w}px, got {c['width']}"
            )
            left_gutter = c["left"] - sb_w
            right_gutter = vw - c["right"]
            assert abs(left_gutter - right_gutter) <= 2, (
                f"card not centered in main column at {vw}px: left={left_gutter}, right={right_gutter}"
            )
        crow = data["crow"]
        assert abs(crow["width"] - expected_w) <= 6, (
            f"composer .crow width at {vw}px should be ~{expected_w}px, got {crow['width']}"
        )
        assert abs((crow["left"] - sb_w) - (vw - crow["right"])) <= 2, (
            f"composer .crow not centered in main column at {vw}px: left={crow['left'] - sb_w}, right={vw - crow['right']}"
        )


def test_layout_role_badges_are_compact_and_body_has_no_avatar_gutter():
    """T1.3 (B4): Assistant, user, and system role badges are compact (<=26px) and .body has no left avatar gutter."""
    probe_js = """() => {
        return Array.from(document.querySelectorAll('.msg')).map(m => {
            const r = m.getBoundingClientRect();
            const b = m.querySelector('.role-badge').getBoundingClientRect();
            const body = m.querySelector('.body').getBoundingClientRect();
            return {
                cls: m.className,
                badgeH: b.height,
                badgeInsetLeft: b.left - r.left,
                bodyInsetLeft: body.left - r.left,
            };
        });
    }"""
    rows, errors = _run(lambda p: p.evaluate(probe_js))
    assert errors == [], errors
    assert len(rows) >= 4
    heights = [r["badgeH"] for r in rows]
    for r in rows:
        assert r["badgeH"] <= 26, f"role-badge too tall (legacy 27x27 .av box?): {r}"
        assert 17 <= r["bodyInsetLeft"] <= 24, f".body has unexpected left gutter: {r}"
        assert abs(r["badgeInsetLeft"] - r["bodyInsetLeft"]) <= 2, (
            f"role-badge and .body left edges should align: {r}"
        )
    assert max(heights) - min(heights) <= 4, f"role-badge heights should be uniform across roles: {heights}"


def test_layout_helm_toggle_opens_and_closes_cleanly():
    """T1.4 + T2.1 (B3): Clicking #panelToggle opens the 300px Helm and clicking again folds it back to 0px."""
    def interact(page):
        w0 = page.evaluate("document.getElementById('cachepanel').getBoundingClientRect().width")
        page.click("#panelToggle")
        page.wait_for_timeout(350)
        s1 = page.evaluate("""() => ({
            w: document.getElementById('cachepanel').getBoundingClientRect().width,
            railVisible: document.getElementById('helmRail').getBoundingClientRect().width > 0,
            ls: localStorage.getItem('ae_helm_fold'),
            txt: document.getElementById('panelToggle').textContent
        })""")
        page.click("#panelToggle")
        page.wait_for_timeout(350)
        s2 = page.evaluate("""() => ({
            w: document.getElementById('cachepanel').getBoundingClientRect().width,
            ls: localStorage.getItem('ae_helm_fold'),
            txt: document.getElementById('panelToggle').textContent
        })""")
        return w0, s1, s2

    (w0, s1, s2), errors = _run(interact)
    assert errors == [], errors
    assert w0 == 0
    assert 295 <= s1["w"] <= 305, s1
    assert s1["railVisible"] is True, s1
    assert s1["ls"] == "0" and s1["txt"] == "⟩", s1
    assert s2["w"] == 0, s2
    assert s2["ls"] == "1" and s2["txt"] == "⟨", s2
