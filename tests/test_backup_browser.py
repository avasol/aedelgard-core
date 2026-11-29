"""Browser checks of explicit backup actions; remote service is simulated."""
import json
from pathlib import Path
import pytest
import _assets
sync_playwright = pytest.importorskip('playwright.sync_api').sync_playwright


def test_inspection_connection_and_transfer_are_separate():
    calls = []
    connected = False
    html = (Path(__file__).resolve().parents[1] / 'tower/templates/backup.html').read_text()
    def route_request(route):
        nonlocal connected
        req = route.request
        path = req.url.split('http://body.test')[-1]
        if _assets.serve(route, path):
            return
        data = json.loads(req.post_data or '{}')
        if req.method == 'POST':
            calls.append((path, data))
        if path == '/backup':
            route.fulfill(content_type='text/html', body=html)
            return
        if path == '/api/backup/preferences':
            body = {'preference': {'mode': 'undecided'}, 'cloud_key_present': connected}
        elif path == '/api/backup/preview':
            body = {'remote_exists': True, 'local_files': 12}
        elif path == '/api/backup/connect':
            connected = True
            body = {'connected': True}
        else:
            body = {'continuous': data.get('continuous', False)}
        route.fulfill(content_type='application/json', body=json.dumps(body))
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=['--no-sandbox'])
        page = browser.new_page()
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.route('**/*', route_request)
        page.goto('http://body.test/backup')
        assert calls == []
        assert not page.locator('#transferPanel').is_visible()
        page.locator('#cloudKey').fill('aedk_synthetic')
        page.locator('#inspect').click()
        page.wait_for_selector('#connect', state='visible')
        assert [c[0] for c in calls] == ['/api/backup/preview']
        page.locator('#cloudKey').fill('aedk_different')
        assert not page.locator('#connect').is_visible()
        page.locator('#inspect').click()
        page.wait_for_selector('#connect', state='visible')
        page.on('dialog', lambda d: d.accept())
        page.locator('#connect').click()
        page.wait_for_selector('#transferPanel', state='visible')
        assert page.locator('#cloudKey').input_value() == ''
        assert not any(c[0].startswith('/api/sync/') for c in calls)
        page.locator('#push').click()
        page.wait_for_function("document.getElementById('cloudMessage').textContent==='Backup completed.'")
        assert calls[-1] == ('/api/sync/push', {'force': False})
        page.locator('#pull').click()
        page.wait_for_function("document.getElementById('cloudMessage').textContent.startsWith('Restore queued')")
        assert calls[-1] == ('/api/sync/pull', {'confirm': True})
        page.locator('#enableSync').click()
        page.wait_for_function("document.getElementById('syncStatus').textContent==='Automatic backup enabled.'")
        assert calls[-1] == ('/api/sync/shadow', {'continuous': True})
        assert not errors
        browser.close()


def test_queued_restore_can_be_cancelled_without_reloading_page():
    html = (Path(__file__).resolve().parents[1] / 'tower/templates/backup.html').read_text()
    pending = False
    calls = []
    def respond(route):
        nonlocal pending
        path = route.request.url.split('http://body.test')[-1]
        if _assets.serve(route, path):
            return
        if path == '/backup':
            route.fulfill(content_type='text/html', body=html)
            return
        if route.request.method == 'POST':
            calls.append(path)
        if path == '/api/backup/preferences':
            body = {'preference': {'mode': 'undecided'}, 'cloud_key_present': True}
        elif path == '/api/sync/pull':
            pending = True
            body = {'restore_pending': True}
        elif path == '/api/backup/restore/cancel':
            pending = False
            body = {'cancelled': True}
        elif path == '/api/backup/restore/status':
            body = {'pending_restore': pending, 'rescue_available': False}
        else:
            body = {}
        route.fulfill(content_type='application/json', body=json.dumps(body))
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=['--no-sandbox'])
        page = browser.new_page()
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.on('dialog', lambda d: d.accept())
        page.route('**/*', respond)
        page.goto('http://body.test/backup')
        page.locator('#pull').click()
        page.wait_for_selector('#cancelRestoreBtn', state='visible')
        page.locator('#cancelRestoreBtn').click()
        page.wait_for_selector('#restoreRecoveryPanel', state='hidden')
        assert calls == ['/api/sync/pull', '/api/backup/restore/cancel']
        assert not pending
        assert not errors
        browser.close()
