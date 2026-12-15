"""Real-Chromium Playwright acceptance suite for the Notarized Obsidian Vault &
Constellation Graph Explorer inside Mind -> Mission (tower/static/signal-notarize.js)."""
from __future__ import annotations

from _fidelity import DRONE, LEVEL, MODEL, history
from _prompt_body import make_tower
from _tower_page import open_page

SCRIPTS = ["signal-bar.js", "signal-notarize.js"]
INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")
ACTIVITY = {"brain_busy": False, "next_action": {"state": "waiting_user", "owner": "user"}}

FALLBACK_DOCS = {
    "next_ui/tower-skin-draft": {
        "ok": True,
        "id": "next_ui/tower-skin-draft",
        "title": "Tower Skin Draft",
        "heading": "next_ui",
        "slug": "tower-skin-draft",
        "kind": "brief",
        "status": "superseded",
        "notarized_at": "2026-11-18T16:00:00Z",
        "sha256": "a" * 64,
        "verified": True,
        "tags": ["notarized", "heading/next_ui", "kind/brief"],
        "supersedes": None,
        "superseded_by": "[[next_ui/three-liveries-canon|Three Liveries Canon]]",
        "body_markdown": "> [!note] Early Draft\nInitial palette notes referencing Signal Bar Protocol.\n",
        "backlinks": ["aedelgard/signal-bar-protocol", "next_ui/three-liveries-canon"],
        "outgoing_links": ["aedelgard/signal-bar-protocol"],
    },
    "aedelgard/signal-bar-protocol": {
        "ok": True,
        "id": "aedelgard/signal-bar-protocol",
        "title": "Signal Bar Protocol",
        "heading": "aedelgard",
        "slug": "signal-bar-protocol",
        "kind": "spec",
        "status": "active",
        "notarized_at": "2026-11-18T16:05:00Z",
        "sha256": "b" * 64,
        "verified": True,
        "tags": ["notarized", "heading/aedelgard", "kind/spec"],
        "supersedes": None,
        "superseded_by": None,
        "body_markdown": "## Overview\nConnects the pulse bar to [[next_ui/tower-skin-draft|Tower Skin Draft]].\n",
        "backlinks": ["next_ui/three-liveries-canon", "next_ui/tower-skin-draft"],
        "outgoing_links": ["next_ui/tower-skin-draft"],
    },
    "next_ui/three-liveries-canon": {
        "ok": True,
        "id": "next_ui/three-liveries-canon",
        "title": "Three Liveries Canon",
        "heading": "next_ui",
        "slug": "three-liveries-canon",
        "kind": "decision",
        "status": "active",
        "notarized_at": "2026-11-18T16:10:00Z",
        "sha256": "c" * 64,
        "verified": True,
        "tags": ["notarized", "heading/next_ui", "kind/decision"],
        "supersedes": "[[next_ui/tower-skin-draft|Tower Skin Draft]]",
        "superseded_by": None,
        "body_markdown": "> [!abstract] Sealed Decision\nCanonizes Obsidian Gold, Starlight Silver, and Forest Moss alongside [[aedelgard/signal-bar-protocol|Signal Bar Protocol]].\n",
        "backlinks": [],
        "outgoing_links": ["aedelgard/signal-bar-protocol", "next_ui/tower-skin-draft"],
    },
}


def _fallback_vault(heading: str = "all") -> dict:
    nodes = list(FALLBACK_DOCS.values())
    docs = nodes if heading in ("", "all") else [d for d in nodes if d["heading"] == heading]
    return {
        "ok": True,
        "active_heading": "next_ui",
        "selected_heading": heading or "all",
        "headings": [
            {"slug": "next_ui", "count": 2, "active": True},
            {"slug": "aedelgard", "count": 1, "active": False},
        ],
        "nodes": nodes,
        "documents": docs,
        "edges": [
            {"source": "next_ui/three-liveries-canon", "target": "next_ui/tower-skin-draft", "kind": "supersedes"},
            {"source": "next_ui/three-liveries-canon", "target": "aedelgard/signal-bar-protocol", "kind": "cross_corridor"},
            {"source": "aedelgard/signal-bar-protocol", "target": "next_ui/tower-skin-draft", "kind": "cross_corridor"},
        ],
        "stats": {
            "total_docs": 3,
            "total_edges": 3,
            "cross_corridor_edges": 2,
            "superseded_count": 1,
            "regraphed_files": 3,
        },
    }


def _open(fn, viewport=(1360, 950), extra_docs=None):
    root, _, client = make_tower(traced=0)

    r_probe = client.post("/api/notarize", json={
        "title": "Tower Skin Draft",
        "heading": "next-ui",
        "kind": "brief",
        "body": "> [!note] Early Draft\nInitial palette notes referencing Signal Bar Protocol.\n",
    })
    has_live_routes = r_probe.status_code == 200
    if has_live_routes:
        client.post("/api/notarize", json={
            "title": "Signal Bar Protocol",
            "heading": "aedelgard",
            "kind": "spec",
            "body": "## Overview\nConnects the pulse bar to [[next_ui/tower-skin-draft|Tower Skin Draft]].\n",
        })
        client.post("/api/notarize", json={
            "title": "Three Liveries Canon",
            "heading": "next-ui",
            "kind": "decision",
            "supersedes": "next_ui/tower-skin-draft",
            "body": "> [!abstract] Sealed Decision\nCanonizes Obsidian Gold, Starlight Silver, and Forest Moss alongside [[aedelgard/signal-bar-protocol|Signal Bar Protocol]].\n",
        })
        for extra in (extra_docs or []):
            client.post("/api/notarize", json=extra)

    def vault_api(args, method="GET"):
        heading = args.get("heading", "all")
        if has_live_routes:
            return client.get(f"/api/notarize/vault?heading={heading}").get_json()
        return _fallback_vault(heading)

    def doc_api(args, method="GET"):
        doc_id = args.get("id", "next_ui/three-liveries-canon")
        if has_live_routes:
            return client.get(f"/api/notarize/doc?id={doc_id}").get_json()
        return FALLBACK_DOCS.get(doc_id, FALLBACK_DOCS["next_ui/three-liveries-canon"])

    def regraph_api(args, method="GET"):
        if has_live_routes:
            return client.post("/api/notarize/regraph", json={}).get_json()
        return _fallback_vault("all")

    api = {
        "/api/history": {"history": history()},
        "/api/model": MODEL,
        "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL,
        "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False},
        "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}},
        "/api/activity": ACTIVITY,
        "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
        "/api/next-ui/live": lambda args: client.get("/api/next-ui/live").get_json(),
        "/api/notarize/vault": vault_api,
        "/api/notarize/doc": doc_api,
        "/api/notarize/regraph": regraph_api,
    }

    def wrapped(page):
        page.wait_for_selector("#sigLead[data-state]")
        page.evaluate("document.querySelector(\"#triadTabs [data-pillar='mind']\").click();"
                      "document.querySelector(\"#mayaSidebar [data-door='mission']\").click()")
        page.wait_for_selector("#notarizeVault")
        return fn(page)

    return open_page(
        "chat.html",
        "/",
        wrapped,
        ctx={"body_version": "1.28.97-mind", "shell_version": "0.28.3", "signal_scripts": SCRIPTS},
        api=api,
        viewport=viewport,
        init_script=INIT,
    )


def test_mission_door_renders_notarized_obsidian_vault_graph_and_traverses_wikilinks_zero_prompt():
    def fn(page):
        page.wait_for_selector("#nvDocList [data-doc-id]")
        page.locator("#nvConstellation summary").click()  # the constellation folds below the notes
        page.wait_for_selector("#nvGraphSvg [data-node-id]")
        headings = page.evaluate("[...document.querySelectorAll('#nvHeadings [data-heading]')].map(b => b.getAttribute('data-heading'))")
        nodes = page.evaluate("[...document.querySelectorAll('#nvGraphSvg [data-node-id]')].map(n => n.getAttribute('data-node-id'))")

        # Click Three Liveries Canon in the document list
        page.locator("#nvDocList [data-doc-id='next_ui/three-liveries-canon']").click()
        page.wait_for_function("document.getElementById('nvReader') && document.getElementById('nvReader').textContent.indexOf('Three Liveries Canon') !== -1")
        reader_first = page.locator("#nvReader").inner_text()

        # Click the wikilink to aedelgard/signal-bar-protocol inside the reader
        page.locator("#nvReader [data-wikilink='aedelgard/signal-bar-protocol']").first.click()
        page.wait_for_function("document.getElementById('nvReader') && document.getElementById('nvReader').textContent.indexOf('Signal Bar Protocol') !== -1")
        reader_second = page.locator("#nvReader").inner_text()

        # Trigger Re-graph vault button
        page.locator("#nvRegraphBtn").click()
        page.wait_for_function("document.getElementById('nvStatusNote') && document.getElementById('nvStatusNote').textContent.toLowerCase().indexOf('re-graph') !== -1")
        status_note = page.locator("#nvStatusNote").inner_text()

        return headings, nodes, reader_first, reader_second, status_note

    (headings, nodes, reader_first, reader_second, status_note), errors, calls = _open(fn)
    assert errors == []
    assert "all" in headings and "next_ui" in headings and "aedelgard" in headings
    assert "next_ui/three-liveries-canon" in nodes
    assert "Obsidian Gold" in reader_first and "Verified" in reader_first
    assert "Signal Bar Protocol" in reader_second
    assert ("POST", "/api/notarize/regraph") in calls
    assert "re-graph" in status_note.lower()


def test_mission_reader_renders_markdown_tables_inline_formatting_and_embedded_svg_schematics():
    rich_body = (
        "- **A stop does not seal the mind.** The stop left no seal.\n"
        "- **Front Door costs about 0.50 EUR per hour** and runs on `router-v3`.\n"
        "- [x] Verify **pilot** status\n\n"
        "---\n\n"
        "### The plan\n\n"
        "| # | Step | Why, against the goal | Waits for operator | Done when |\n"
        "|---|---|---|---|---|\n"
        "| 1 | Bring the pilot up | nothing can be shown while down | done on word | **done**: the edge answers from [[aedelgard/signal-bar-protocol|Signal Bar Protocol]] |\n"
        "| 2 | Build and deploy router image `v3` | model call must work | **operator word**: a build and deploy | router answers |\n\n"
        "### Collapsed single-line table recovery\n\n"
        "| Gate | Verdict | |---|---| | W2 Hook | **passed** `7/7` |\n\n"
        "```svg Pilot & Router v3 Topology\n"
        "<svg viewBox=\"0 0 600 160\" xmlns=\"http://www.w3.org/2000/svg\" onload=\"window.__xss=1\">\n"
        "  <script>window.__xss=2</script>\n"
        "  <rect width=\"600\" height=\"160\" rx=\"10\" fill=\"#080c14\" stroke=\"#d4a853\"/>\n"
        "  <text x=\"30\" y=\"85\" fill=\"#d4a853\">Router v3 Container</text>\n"
        "</svg>\n"
        "```\n"
    )
    FALLBACK_DOCS["next_ui/three-liveries-canon"]["body_markdown"] = rich_body

    def fn(page):
        page.evaluate(
            "(body) => fetch('/api/notarize', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({title: 'Three Liveries Canon', heading: 'next-ui', kind: 'decision', overwrite: true, body})}).catch(() => {})",
            rich_body,
        )
        page.locator("#nvRegraphBtn").click()
        page.wait_for_selector("#nvDocList [data-doc-id='next_ui/three-liveries-canon']")
        page.locator("#nvDocList [data-doc-id='next_ui/three-liveries-canon']").click()
        page.wait_for_selector("#nvReader table.nv-table")

        return page.evaluate(
            "() => {"
            "  const reader = document.getElementById('nvReader');"
            "  const tables = [...reader.querySelectorAll('table.nv-table')];"
            "  const strongs = [...reader.querySelectorAll('strong')].map(n => n.textContent.trim());"
            "  const codes = [...reader.querySelectorAll('code.nv-inline-code')].map(n => n.textContent.trim());"
            "  const tableWikilinks = [...reader.querySelectorAll('table.nv-table [data-wikilink]')].map(n => n.getAttribute('data-wikilink'));"
            "  const fig = reader.querySelector('figure.nv-schematic');"
            "  const svg = fig ? fig.querySelector('svg') : null;"
            "  const cap = fig ? fig.querySelector('.nv-schematic-cap') : null;"
            "  const checkbox = reader.querySelector('input[type=checkbox]');"
            "  const hr = reader.querySelector('hr.nv-hr');"
            "  return {"
            "    tableCount: tables.length,"
            "    firstTableRows: tables[0] ? tables[0].querySelectorAll('tbody tr').length : 0,"
            "    firstTableHeaders: tables[0] ? [...tables[0].querySelectorAll('thead th')].map(n => n.textContent.trim()) : [],"
            "    strongs, codes, tableWikilinks,"
            "    hasSvg: !!svg,"
            "    svgText: svg ? svg.textContent.trim() : '',"
            "    svgHasScript: svg ? !!svg.querySelector('script') : false,"
            "    svgHasOnload: svg ? svg.hasAttribute('onload') : false,"
            "    caption: cap ? cap.textContent.trim() : '',"
            "    hasCheckbox: !!(checkbox && checkbox.checked),"
            "    hasHr: !!hr,"
            "    rawText: reader.innerText,"
            "    xss: window.__xss || 0"
            "  };"
            "}"
        )

    res, errors, _ = _open(fn, extra_docs=[{
        "title": "Three Liveries Canon",
        "heading": "next-ui",
        "kind": "decision",
        "overwrite": True,
        "body": rich_body,
    }])
    assert errors == []
    assert res["tableCount"] >= 2, f"Expected both multi-line and single-line tables to render, got {res}"
    assert res["firstTableRows"] == 2
    assert "Step" in res["firstTableHeaders"] and "Done when" in res["firstTableHeaders"]
    assert "A stop does not seal the mind." in res["strongs"]
    assert "Front Door costs about 0.50 EUR per hour" in res["strongs"]
    assert "done" in res["strongs"]
    assert "v3" in res["codes"] and "router-v3" in res["codes"]
    assert "aedelgard/signal-bar-protocol" in res["tableWikilinks"]
    assert res["hasSvg"] is True
    assert "Router v3 Container" in res["svgText"]
    assert res["caption"] == "Pilot & Router v3 Topology"
    assert res["svgHasScript"] is False and res["svgHasOnload"] is False and res["xss"] == 0
    assert res["hasCheckbox"] is True and res["hasHr"] is True
    assert "|---|---|" not in res["rawText"]
    assert "**A stop" not in res["rawText"]
