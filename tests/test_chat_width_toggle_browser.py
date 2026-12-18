"""Acceptance tests for Option C: fluid ultrawide chat column width with a
Reading | Wide | Full toggle persisted per-browser in localStorage.

Verifies that:
1. Static contracts: aedelgard-chat.css declares the three data-col-width
   presets on .chatcol (immune to livery :root --col-max overrides),
   tower/static/chat-width.js exists, and chat.html wires #colWidthToggle +
   /static/chat-width.js while staying within the 4550-line ceiling.
2. In real Chromium at ultrawide (2560x1080):
   - Default ('wide') expands cards and composer well past 1160px (~84% up to
     2000px).
   - Clicking Reading narrows to ~916px (960 - 44), updates aria-pressed and
     localStorage['ae_col_width'] = 'reading', and survives reload.
   - Clicking Full expands to ~94% (up to 2800px), persists, and survives reload.
   - Applying a livery (:root inline --col-max: 1160px) never collapses the
     chosen Wide or Full column back to 1160px.
3. At laptop width (1600x900), default ('wide') still resolves to ~1116px so
   existing laptop/desktop geometry stays intact.
"""
from __future__ import annotations

import re
from pathlib import Path

from tests._tower_page import open_page

ROOT = Path(__file__).resolve().parent.parent

_SAMPLE_HISTORY = {
    "history": [
        {"role": "user", "origin": "user", "text": "Check ultrawide layout", "ts": "2026-12-18T09:00:00Z"},
        {"role": "assistant", "origin": "mind", "text": "Layout verified across viewports.", "ts": "2026-12-18T09:00:05Z"},
    ]
}


def test_width_toggle_static_contracts():
    css = (ROOT / "tower/static/aedelgard-chat.css").read_text(encoding="utf-8")
    assert ':root[data-col-width="reading"] .chatcol' in css
    assert ':root[data-col-width="wide"] .chatcol' in css
    assert ':root[data-col-width="full"] .chatcol' in css
    assert "960px" in css
    assert re.search(r"container-type\s*:\s*inline-size", css), (
        ".chatcol must declare container-type: inline-size so cqi aligns cards and composer"
    )
    assert re.search(r"clamp\(\s*1160px\s*,\s*84cqi\s*,\s*2000px\s*\)", css), (
        "wide preset must use clamp(1160px, 84cqi, 2000px)"
    )
    assert re.search(r"clamp\(\s*1160px\s*,\s*94cqi\s*,\s*2800px\s*\)", css), (
        "full preset must use clamp(1160px, 94cqi, 2800px)"
    )
    assert re.search(
        r"@media\s*\(\s*max-width\s*:\s*1200px\s*\)[^{]*\{[^}]*\.col-width-seg[^}]*display\s*:\s*none",
        css,
        re.S,
    ), ".col-width-seg must hide at <=1200px so 1024px header has no #tideChip/#compassDial overlap"

    js_path = ROOT / "tower/static/chat-width.js"
    assert js_path.is_file(), "tower/static/chat-width.js must exist"
    js = js_path.read_text(encoding="utf-8")
    assert "ae_col_width" in js

    html = (ROOT / "tower/templates/chat.html").read_text(encoding="utf-8")
    assert 'id="colWidthToggle"' in html
    assert "/static/chat-width.js" in html
    assert len(html.splitlines()) <= 4550


def test_ultrawide_fluid_width_toggle_and_livery_immunity_in_chromium():
    def _measure(page):
        return page.evaluate(
            """() => {
            const cc = document.querySelector('.chatcol').getBoundingClientRect();
            const card = document.querySelector('.msg').getBoundingClientRect();
            const crow = document.querySelector('.crow').getBoundingClientRect();
            const mode = document.documentElement.dataset.colWidth || '';
            const stored = window.localStorage.getItem('ae_col_width');
            const pressed = Array.from(document.querySelectorAll('#colWidthToggle [data-col-width]'))
                .map(b => [b.dataset.colWidth, b.getAttribute('aria-pressed')]);
            return {
                ccWidth: cc.width,
                cardWidth: card.width,
                crowWidth: crow.width,
                mode,
                stored,
                pressed,
            };
            }"""
        )

    def _probe_ultrawide(page):
        page.wait_for_selector(".msg .body", timeout=10000)
        page.wait_for_selector("#colWidthToggle [data-col-width='wide']", timeout=10000)

        initial = _measure(page)

        # Simulate aedelgard-nav.js applying a livery token onto :root
        page.evaluate("() => document.documentElement.style.setProperty('--col-max', '1160px')")
        after_livery = _measure(page)

        # Switch to Reading and verify persistence across reload
        page.click("#colWidthToggle [data-col-width='reading']")
        reading = _measure(page)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector(".msg .body", timeout=10000)
        reading_reloaded = _measure(page)

        # Switch to Full and verify persistence across reload
        page.click("#colWidthToggle [data-col-width='full']")
        full = _measure(page)
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector(".msg .body", timeout=10000)
        full_reloaded = _measure(page)

        # Livery override while in Full must not collapse width
        page.evaluate("() => document.documentElement.style.setProperty('--col-max', '1160px')")
        full_after_livery = _measure(page)

        return {
            "initial": initial,
            "after_livery": after_livery,
            "reading": reading,
            "reading_reloaded": reading_reloaded,
            "full": full,
            "full_reloaded": full_reloaded,
            "full_after_livery": full_after_livery,
        }

    res, errors, _calls = open_page(
        _probe_ultrawide,
        viewport=(2560, 1080),
        api={"/api/history": _SAMPLE_HISTORY},
    )
    assert errors == [], f"browser errors: {errors}"

    # Default 'wide' at 2560px: chatcol ~2300px -> 84% ~1932px -> card ~1888px
    init = res["initial"]
    assert init["mode"] == "wide", init
    assert init["cardWidth"] >= 1750, f"default wide should expand on ultrawide, got {init}"
    assert abs(init["cardWidth"] - init["crowWidth"]) <= 6, init
    assert dict(init["pressed"]) == {"reading": "false", "wide": "true", "full": "false"}

    # Livery inline :root --col-max: 1160px must NOT collapse wide
    assert abs(res["after_livery"]["cardWidth"] - init["cardWidth"]) <= 4, res["after_livery"]

    # Reading: 960px - 44px = 916px (+/- 8)
    for label in ("reading", "reading_reloaded"):
        r = res[label]
        assert r["mode"] == "reading", r
        assert r["stored"] == "reading", r
        assert abs(r["cardWidth"] - 916) <= 10, f"{label}: expected ~916px, got {r}"
        assert dict(r["pressed"]) == {"reading": "true", "wide": "false", "full": "false"}

    # Full: 94% of ~2300px ~2162px -> card ~2118px (>= 2000px), immune to livery
    for label in ("full", "full_reloaded", "full_after_livery"):
        f = res[label]
        assert f["mode"] == "full", f
        assert f["stored"] == "full", f
        assert f["cardWidth"] >= 2000, f"{label}: expected >= 2000px in full mode, got {f}"
        assert f["cardWidth"] > init["cardWidth"] + 100, f"{label} should be wider than wide: {f} vs {init}"


def test_laptop_1600_default_wide_stays_at_1160px():
    def _probe_laptop(page):
        page.wait_for_selector(".msg .body", timeout=10000)
        return page.evaluate(
            """() => {
            const cc = document.querySelector('.chatcol').getBoundingClientRect();
            const card = document.querySelector('.msg').getBoundingClientRect();
            return {ccWidth: cc.width, cardWidth: card.width, mode: document.documentElement.dataset.colWidth};
            }"""
        )

    data, errors, _calls = open_page(
        _probe_laptop,
        viewport=(1600, 900),
        api={"/api/history": _SAMPLE_HISTORY},
    )
    assert errors == [], f"browser errors: {errors}"
    assert data["mode"] == "wide", data
    expected = min(1160, data["ccWidth"]) - 44
    assert abs(data["cardWidth"] - expected) <= 8, (
        f"at 1600px laptop width, default wide should stay ~{expected}px, got {data}"
    )


def test_cachepanel_initial_fold_has_zero_boot_transition():
    """Initial boot-time fold of #cachepanel must be instant (no 280ms transition)
    so workspace geometry (e.g. #brainStrip in Connections) is final on first paint."""
    css = (ROOT / "tower/static/aedelgard-chat.css").read_text(encoding="utf-8")
    assert re.search(r"\.cachepanel\.no-anim\s*\{[^}]*transition\s*:\s*none", css), (
        "aedelgard-chat.css must define .cachepanel.no-anim{transition:none} for instant boot fold"
    )
    panel_js = (ROOT / "tower/static/chat-cache-panel.js").read_text(encoding="utf-8")
    assert "no-anim" in panel_js, (
        "chat-cache-panel.js must suppress boot-time fold transition with no-anim"
    )

    init_script = """
        window.__cpBootTransitions = [];
        document.addEventListener('transitionrun', (e) => {
            if (e.target && e.target.id === 'cachepanel') {
                window.__cpBootTransitions.push(e.propertyName);
            }
        }, true);
    """

    def _probe(page):
        return page.evaluate(
            """() => {
            const cp = document.getElementById('cachepanel');
            const rect = cp.getBoundingClientRect();
            const anims = cp.getAnimations().map(a => a.transitionProperty || a.animationName || 'anim');
            return {
                folded: cp.classList.contains('folded'),
                noAnimLeftBehind: cp.classList.contains('no-anim'),
                width: rect.width,
                anims,
                bootTransitions: window.__cpBootTransitions || [],
            };
            }"""
        )

    data, errors, _calls = open_page(
        _probe,
        viewport=(1280, 900),
        api={"/api/history": _SAMPLE_HISTORY},
        init_script=init_script,
    )
    assert errors == [], f"browser errors: {errors}"
    assert data["folded"] is True, data
    assert data["noAnimLeftBehind"] is False, (
        f"no-anim class should be removed after initial fold so toggle clicks still animate: {data}"
    )
    assert data["width"] == 0, f"cachepanel must be 0px wide immediately on load, got {data}"
    assert data["anims"] == [], (
        f"cachepanel must not run a boot-time width/flex-basis transition: {data}"
    )
    assert data["bootTransitions"] == [], (
        f"cachepanel triggered a boot-time CSS transition during load: {data}"
    )

