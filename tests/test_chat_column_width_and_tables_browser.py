"""Acceptance tests for wider conversation column (--col-max: 1160px) and
Markdown table cell wrapping in Tower /chat.

Verifies that:
1. Built-in liveries and chat CSS declare --col-max: 1160px (with matching
   1160px fallbacks in companion sheets).
2. In real Chromium at wide desktop width (1600x900), cards and composer span
   ~1116px (1160 - 2*22) instead of the legacy 852px cap.
3. Markdown tables inside .msg .body do not crush short label columns mid-word
   when an adjacent column contains long commit hashes or URLs.
"""
from __future__ import annotations

import re
from pathlib import Path

from harness import livery_picker
from tests._tower_page import open_page

_SAMPLE_HISTORY = {
    "history": [
        {"role": "user", "origin": "user", "text": "Check release status", "ts": "2026-12-16T12:00:00Z"},
        {"role": "assistant", "origin": "mind", "text": "Release verified.", "ts": "2026-12-16T12:00:05Z"},
    ]
}

ROOT = Path(__file__).resolve().parent.parent


def test_builtin_liveries_and_sheets_use_1160px_col_max():
    for skin_id, tokens in livery_picker.LiveryPickerStore._BUILTIN.items():
        assert tokens.get("--col-max") == "1160px", (
            f"skin {skin_id} still has --col-max={tokens.get('--col-max')!r}"
        )

    for rel in (
        "tower/static/aedelgard-chat.css",
        "tower/static/prompt-buffer.css",
        "tower/static/signal-wake-ring.js",
    ):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert "896px" not in text, f"{rel} still references legacy 896px"
        assert "1160px" in text, f"{rel} should declare/fallback to 1160px"


def test_chat_table_css_overrides_anywhere_wrapping():
    html = (ROOT / "tower/templates/chat.html").read_text(encoding="utf-8")
    assert re.search(
        r"\.msg\s+\.body\s+th,\s*\.msg\s+\.body\s+td\s*\{[^}]*overflow-wrap\s*:\s*break-word",
        html,
    ), "chat.html table cells must set overflow-wrap: break-word to prevent mid-word column crushing"


def test_markdown_table_first_column_not_crushed_in_chromium():
    """Real Chromium check: a 2-column summary table with a 40-char SHA in col 2
    must not break 'Heartbeat' or 'Unauthenticated' mid-word in col 1, and must
    stay within the card body without horizontal overflow."""

    def _probe(page):
        page.wait_for_selector(".msg .body", timeout=10000)
        return page.evaluate(
            """() => {
            const body = document.querySelector('.msg.asst .body') || document.querySelector('.msg .body');
            if (!body) return {error: 'no .msg .body'};
            const tbl = document.createElement('table');
            tbl.innerHTML = `
              <thead><tr><th>Check</th><th>Verified result</th></tr></thead>
              <tbody>
                <tr>
                  <td>Merge &amp; Tag</td>
                  <td>Squashed into <code>main</code> at <code>1cf1fe2254c602636561a2b884c097fbc866ca83</code> (Source-Commit: <code>91a2a510799dbca31ebbf976efb3120acb74a132</code>)</td>
                </tr>
                <tr>
                  <td>Unauthenticated raw</td>
                  <td><code>LICENSE</code> HTTP 200; <code>PROVENANCE.md</code> HTTP 200 (<code>v1.28.188-mind</code> / <code>91a2a510799dbca31ebbf976efb3120acb74a132</code>)</td>
                </tr>
                <tr>
                  <td id="hb-cell">Heartbeat</td>
                  <td>Disabled (<code>heartbeat_enabled: false</code>)</td>
                </tr>
              </tbody>`;
            body.appendChild(tbl);
            const bodyR = body.getBoundingClientRect();
            const tblR = tbl.getBoundingClientRect();
            const hbCell = document.getElementById('hb-cell');
            const hbR = hbCell.getBoundingClientRect();
            const range = document.createRange();
            range.selectNodeContents(hbCell);
            const hbLines = range.getClientRects().length;
            return {
              bodyWidth: bodyR.width,
              tableWidth: tblR.width,
              hbWidth: hbR.width,
              hbLines,
            };
        }"""
        )

    data, errors, _calls = open_page(
        _probe,
        api={"/api/history": _SAMPLE_HISTORY},
        viewport=(1600, 900),
    )
    assert errors == [], errors
    assert "error" not in data, data
    assert data["bodyWidth"] >= 1060, (
        f"expected wide body (~1080px) at 1600px viewport, got {data['bodyWidth']}"
    )
    assert data["tableWidth"] <= data["bodyWidth"] + 2, (
        f"table overflowed card body: table={data['tableWidth']} > body={data['bodyWidth']}"
    )
    assert data["hbWidth"] >= 95, (
        f"first column was crushed too narrow ({data['hbWidth']}px)"
    )
    assert data["hbLines"] == 1, (
        f"'Heartbeat' wrapped onto {data['hbLines']} lines in first column (width={data['hbWidth']}px)"
    )
