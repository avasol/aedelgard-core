"""Real Chromium DOM/JS against Flask test client; no external server or keys."""
from unittest.mock import MagicMock, patch
import pytest
sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
from tower.app import create_tower
from harness import local_keyring as lk


def test_local_setup_and_keys_in_browser(tmp_path, monkeypatch):
    monkeypatch.delenv('AEDELGARD_AEDK', raising=False)
    monkeypatch.setenv('AEDELGARD_DOTENV', str(tmp_path / '.env'))
    monkeypatch.setenv('AGENT_PROVIDER', 'openai')
    app = create_tower(agent=None, scheduler=None)
    app.config['TESTING'] = True
    client = app.test_client()
    errors = []
    urls = []

    def dispatch(route):
        from urllib.parse import urlsplit
        req = route.request
        parsed = urlsplit(req.url)
        urls.append(req.url)
        if parsed.hostname != 'body.test':
            route.abort()
            return
        path = parsed.path
        if path == '/api/relaunch':
            # Never restart a real process during a UI test.
            route.fulfill(status=200, content_type='application/json', body='{"status":"ok"}')
            return
        # httpx.get/post are the IN-PROCESS client calls the Flask app makes
        # (setup reads + the live key probe). The browser never leaves
        # body.test (asserted below), so mocking these keeps the test offline
        # while still exercising the real UI flow.
        with patch('httpx.get', return_value=MagicMock(status_code=200, json=lambda: {})), \
             patch('httpx.post', return_value=MagicMock(status_code=200, json=lambda: {})):
            r = client.open(path + ('?' + parsed.query if parsed.query else ''),
                method=req.method, data=req.post_data,
                content_type=req.headers.get('content-type'))
        route.fulfill(status=r.status_code, headers=dict(r.headers), body=r.get_data())

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=['--no-sandbox'])
        page = browser.new_page()
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.route('**/*', dispatch)
        page.goto('http://body.test/setup')
        # The "existing Aedelgard mind" door is now FIRST-CLASS and VISIBLE
        # (2026-09-30, the cross-body setup fix) — previously it hid inside a
        # collapsed <details> labelled "cloud backup key", so a returning user
        # could enter a model key but not their own Aedelgard key. It remains
        # OPTIONAL: local onboarding with a model key must still work without it.
        assert page.locator('#btnVerifyAedk').is_visible()
        page.locator('#btnProceedToBrain').click()
        assert 'accept' in page.locator('#msg1').inner_text()
        assert not page.locator('#movement2').is_visible()
        page.locator('#consent').check()
        page.locator('#btnProceedToBrain').click()
        # 2026-10-22: onboarding is now THREE movements (5c55dc2). Movement 2 is
        # key-probe + model; verify unlocks "Continue to capabilities"; then
        # Awaken on movement 3. The old single-step flow (#brainKey -> #btnAwaken)
        # no longer exists.
        page.locator('.provider-card').filter(has_text='OpenAI').click()
        page.locator('#brainKey').fill('sk-synthetic-browser-only')
        page.locator('#btnVerifyKey').click()
        page.wait_for_function(
            "document.getElementById('btnToCapabilities').disabled === false")
        page.locator('#btnToCapabilities').click()
        page.locator('#btnAwaken').click()
        page.wait_for_function("document.getElementById('msg3').className.includes('ok')")
        assert lk.configured(tmp_path / '.env')
        assert 'sk-synthetic-browser-only' not in (tmp_path / '.env').read_text()
        page.goto('http://body.test/keys')
        page.wait_for_selector('#providers .slot')
        assert 'Local mode' in page.locator('#noAedk').inner_text()
        assert page.get_by_text('Return to the anchor', exact=True).count() == 0
        assert page.get_by_text('Aedelgard anchor', exact=True).count() == 0
        assert not page.locator('#aedkCard').is_visible()
        assert 'sk-synthetic-browser-only' not in page.content()
        assert not errors
        assert all(url.startswith('http://body.test/') for url in urls)
        browser.close()
