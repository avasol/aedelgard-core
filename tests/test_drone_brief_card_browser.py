"""Browser acceptance — the card shows the stored bytes exactly and proves it
with the checksum (docs/SPEC_drone_brief_card.md §3)."""
import hashlib

import pytest

from harness import drone_brief as db
from tests.test_drone_service import setup, _proj  # noqa: F401  (fixture)

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

JID = "abcdef012345"
BASE = "http://127.0.0.1:9"  # a secure context, so crypto.subtle exists; never contacted


def _card(setup, text, tamper=False):
    from tower.app import create_tower
    client = create_tower(agent=None, scheduler=None).test_client()
    data, _ = setup()
    rec = db.record(data / "drone", JID, user_text=text, system_text="s", tools=[],
                    sources=["brief"], composed_at="2026-10-25T10:00:00+00:00")
    html = client.get(f"/drone/brief/{JID}").get_data(as_text=True)
    if tamper:
        html = html.replace(rec["sha256"], "0" * 64)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            page.route("**/*", lambda r: r.fulfill(content_type="text/html", body=html)
                       if r.request.url.startswith(BASE + "/drone/brief/")
                       else r.fulfill(status=404, body=""))
            page.goto(f"{BASE}/drone/brief/{JID}")
            page.wait_for_function("document.getElementById('briefCheck').textContent.trim() !== ''",
                                   timeout=3000)
            return rec, page.evaluate("""() => ({
                text: document.getElementById('briefText').textContent,
                check: document.getElementById('briefCheck').textContent,
                open: document.getElementById('briefFixed').open,
                time: document.getElementById('briefTime').getAttribute('datetime')})""")
        finally:
            browser.close()


def test_exact_bytes_and_match(setup):
    text = "\nleading newline kept\ngoal=fix <script>x</script> & 'q' \"dq\"\n  indented\ttab\nåäö ✓"
    rec, got = _card(setup, text)
    assert got["text"] == text
    assert hashlib.sha256(got["text"].encode("utf-8")).hexdigest() == rec["sha256"]
    assert "✓ matches" in got["check"]
    assert got["open"] is False
    assert got["time"] == "2026-10-25T10:00:00+00:00"


def test_mismatch_is_shown(setup):
    _, got = _card(setup, "goal=g", tamper=True)
    assert "✗ differs" in got["check"]
