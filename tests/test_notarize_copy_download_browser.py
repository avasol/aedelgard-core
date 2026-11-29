"""Real-Chromium Playwright acceptance tests for Copy and Download as Markdown
controls on notarized Mission documents (tower/static/signal-notarize.js)."""
from __future__ import annotations

from pathlib import Path

from _fidelity import DRONE, LEVEL, MODEL, history
from _prompt_body import make_tower
from _tower_page import open_page

SCRIPTS = ["signal-bar.js", "signal-notarize.js"]
INIT = (
    "window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
    "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;"
    "window.__copiedText = null;"
    "try {"
    "  Object.defineProperty(navigator, 'clipboard', {"
    "    configurable: true,"
    "    value: { writeText: function(t){ window.__copiedText = String(t); return Promise.resolve(); } }"
    "  });"
    "} catch (e) {}"
)
ACTIVITY = {"brain_busy": False, "next_action": {"state": "waiting_user", "owner": "user"}}


def _open(fn, *, docs: list[dict], doc_override=None):
    _, _, client = make_tower(traced=0)
    for spec in docs:
        resp = client.post("/api/notarize", json=spec)
        assert resp.status_code == 200, f"notarize seed failed: {resp.get_data(as_text=True)}"

    def vault_api(args, method="GET"):
        heading = args.get("heading", "all")
        return client.get(f"/api/notarize/vault?heading={heading}").get_json()

    def doc_api(args, method="GET"):
        if doc_override is not None:
            return doc_override
        doc_id = args.get("id", "")
        return client.get(f"/api/notarize/doc?id={doc_id}").get_json()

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
    }

    def wrapped(page):
        page.wait_for_selector("#sigLead[data-state]")
        page.evaluate(
            'document.querySelector("#triadTabs [data-pillar=\'mind\']").click();'
            'document.querySelector("#mayaSidebar [data-door=\'mission\']").click()'
        )
        page.wait_for_selector("#notarizeVault")
        page.wait_for_selector("#nvReader .nv-reader-title", timeout=5000)
        return fn(page)

    return open_page(
        "chat.html",
        "/",
        wrapped,
        ctx={"body_version": "1.28.128-mind", "shell_version": "0.28.3", "signal_scripts": SCRIPTS},
        api=api,
        viewport=(1360, 950),
        init_script=INIT,
    )


def test_mission_reader_copy_strips_notarization_header_and_downloads_markdown():
    """Copy copies the complete notarized body minus the notarization header;
    Download .md downloads a <slug>.md file with the same clean Markdown."""
    author_body = (
        "## Quarterly Summary\n\n"
        "A clean body with **bold text**, `inline_code`, and a table:\n\n"
        "| Metric | Value |\n"
        "|---|---:|\n"
        "| Latency | 12 ms |\n"
        "| Pass Rate | 99.4% |\n\n"
        "> [!note] Operator Remark\n"
        "> Keep this callout — only the notarization header is stripped.\n"
    )

    def fn(page):
        page.wait_for_selector("#nvCopyBtn", timeout=5000)
        page.wait_for_selector("#nvDownloadBtn", timeout=5000)

        copy_btn = page.locator("#nvCopyBtn")
        dl_btn = page.locator("#nvDownloadBtn")
        assert copy_btn.is_visible()
        assert dl_btn.is_visible()

        copy_btn.click()
        page.wait_for_function("() => window.__copiedText !== null", timeout=5000)
        copied = page.evaluate("() => window.__copiedText")
        btn_after = copy_btn.inner_text().strip()

        with page.expect_download(timeout=5000) as dl_info:
            dl_btn.click()
        download = dl_info.value
        suggested = download.suggested_filename
        dl_path = download.path()
        downloaded = Path(dl_path).read_text(encoding="utf-8") if dl_path else ""

        return {
            "copied": copied,
            "btn_after": btn_after,
            "suggested": suggested,
            "downloaded": downloaded,
        }

    res, errors, _ = _open(
        fn,
        docs=[
            {
                "title": "Export Check",
                "heading": "ops",
                "kind": "audit",
                "body": author_body,
            }
        ],
    )
    assert errors == [], f"Unexpected browser errors: {errors}"
    assert res["btn_after"].lower().startswith("copied"), f"Expected Copied feedback, got {res['btn_after']!r}"
    assert res["suggested"] == "export-check.md", f"Unexpected download filename: {res['suggested']!r}"

    for label, text in (("copied", res["copied"]), ("downloaded", res["downloaded"])):
        assert "## Quarterly Summary" in text, f"{label} missing body heading: {text!r}"
        assert "| Latency | 12 ms |" in text, f"{label} missing table row: {text!r}"
        assert "> [!note] Operator Remark" in text, f"{label} stripped non-notarization callout: {text!r}"
        assert "[!abstract] Notarized" not in text, f"{label} still contains notarization callout header: {text!r}"
        assert "sealed by SHA-256" not in text, f"{label} still contains SHA-256 seal header line: {text!r}"
        assert "sha256:" not in text, f"{label} contains YAML frontmatter: {text!r}"
        assert "notarized_at:" not in text, f"{label} contains YAML frontmatter: {text!r}"
        assert text.strip().startswith("## Quarterly Summary"), (
            f"{label} should begin with author content, got: {text[:120]!r}"
        )


def test_mission_reader_copy_preserves_plain_body_without_notarization_header():
    """If a document body has no notarization header, Copy returns the full body intact."""

    def fn(page):
        page.wait_for_selector("#nvCopyBtn", timeout=5000)
        page.locator("#nvCopyBtn").click()
        page.wait_for_function("() => window.__copiedText !== null", timeout=5000)
        return page.evaluate("() => window.__copiedText")

    copied, errors, _ = _open(
        fn,
        docs=[{"title": "Plain Note", "heading": "ops", "kind": "note", "body": "Seed body"}],
        doc_override={
            "ok": True,
            "id": "ops/plain-note",
            "title": "Plain Note",
            "heading": "ops",
            "slug": "plain-note",
            "kind": "note",
            "status": "active",
            "verified": True,
            "sha256": "c" * 64,
            "body_markdown": "First paragraph without seal header.\n\nSecond paragraph.\n",
        },
    )
    assert errors == [], f"Unexpected browser errors: {errors}"
    assert "First paragraph without seal header." in copied
    assert "Second paragraph." in copied
