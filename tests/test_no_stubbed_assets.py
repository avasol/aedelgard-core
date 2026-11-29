"""No browser test may measure a page whose stylesheet was stubbed out.

THE WOUND (I-031, filed 2026-11-05, fixed here)
`tests/_fidelity.py` answered every request that was not a known API path with
`{}` and a JSON content-type — including `/static/aedelgard-chat.css`. The
browser parsed zero rules from the shared sheet, so every geometry assertion
made through that harness measured ONLY the inline `<style>` blocks in
chat.html while believing it measured the app. Measured 2026-11-05: `.body`
computed 16px/normal instead of the shipped 15.5px/1.8.

WHY THAT MATTERED MORE THAN A WRONG NUMBER
Because the sheet was invisible, the FOUR fidelity suites pinned values that
disagree with the app as it actually renders — and they passed only through
the blind spot. Serving the real sheet exposed two of them at once (see
test_the_two_spec_pins_hold_on_the_real_page below). A green suite that never
touches the artifact that ships is S005's class, and this one lived inside the
test harness itself.

This file is the ratchet: it fails if the fixture ever stubs a local asset
again, and it re-pins the two spec requirements (docs/SPEC_convoy9.md F2.3 and
F3.4) on a page wearing the real sheet.
"""
from pathlib import Path

import pytest

import _fidelity as F

SHEET = "aedelgard-chat.css"


def test_the_shared_sheet_is_served_and_parses():
    """The fixture must hand the browser the real sheet, not JSON `{}`."""

    def fn(page):
        return page.evaluate(
            """Array.from(document.styleSheets).map(s => {
                 try { return [s.href, s.cssRules.length]; }
                 catch (e) { return [s.href, -1]; } })""")

    sheets, _ = F.run(fn)
    served = [(h, n) for h, n in sheets if h and h.endswith(SHEET)]
    assert served, f"the shared sheet was never served: {sheets}"
    assert served[0][1] > 50, f"the sheet was served but parsed {served[0][1]} rules"


def test_a_missing_static_asset_is_not_answered_with_json():
    """A nonexistent /static/ path must 404 — never a JSON body."""

    def fn(page):
        return page.evaluate(
            """async () => {
                 const r = await fetch('/static/definitely-not-here.css');
                 return [r.status, r.headers.get('content-type')];
               }""")

    (status, ctype), errors = F.run(fn)
    assert not errors, errors
    assert status == 404, f"missing asset returned {status}"
    assert "json" not in (ctype or ""), f"missing asset answered with {ctype}"


def test_the_two_spec_pins_hold_on_the_real_page():
    """F2.3 (timestamp top within 24px) and F3.4 (disabled Send still amber).

    Both were pinned by the fidelity suite and both were violated by the app —
    invisible while the sheet was stubbed.
    """

    def fn(page):
        card = page.locator(".msg.assistant").first
        return page.evaluate(
            """() => {
                 const m = document.querySelector('.msg.assistant');
                 const r = m.getBoundingClientRect();
                 const t = m.querySelector('.msg-ts');
                 const send = document.querySelector('#send');
                 return {inset: t.getBoundingClientRect().top - r.top,
                         sendBg: getComputedStyle(send).backgroundColor,
                         sendDisabled: send.disabled};
               }""")

    d, errors = F.run(fn)
    assert not errors, errors
    assert d["inset"] <= 24, f"F2.3: timestamp sits {d['inset']:.1f}px below the card top"
    assert d["sendDisabled"], "F3.4: an empty composer should leave Send disabled"
    r, g, b = F.rgba(d["sendBg"])[:3]
    assert r >= 200 and 140 <= g <= 200 and b <= 140, (
        f"F3.4: disabled Send should stay amber, got {d['sendBg']}")
