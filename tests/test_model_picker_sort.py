"""The brain picker sorts by the job: cost, cost with cache, speed, context."""
import io
import json
from types import SimpleNamespace
from urllib.parse import urlsplit
import pytest
from tower.app import create_tower


def _cost(i, o, cached=None, write=None):
    return {'input_per_1m': i, 'output_per_1m': o,
            'cached_input_per_1m': cached, 'cache_write_per_1m': write}


CATALOGUE = {'models': [
    # Cheapest list price, but no caching: full price every turn.
    {'id': 'plain', 'provider': 'local', 'tier': 'fast', 'context_window': 128000,
     'caching': 'none', 'cost': _cost(0.15, 0.6)},
    # Dearer list price, cheap cache reads: wins with cache. Catalogue says slow.
    {'id': 'cached', 'provider': 'local', 'tier': 'micro', 'context_window': 1000000,
     'caching': 'automatic', 'cost': _cost(0.5, 2, 0.01),
     'classification': {'latency': 'high'}},
    # No price at all: always last on a cost sort.
    {'id': 'small-fixture', 'provider': 'local', 'tier': 'flagship', 'context_window': 32000}]}


@pytest.fixture
def setup(monkeypatch, tmp_path):
    import os
    monkeypatch.setattr(os, "environ", dict(os.environ))
    monkeypatch.setattr('urllib.request.urlopen', lambda *a, **kw: io.BytesIO(json.dumps(CATALOGUE).encode()))
    monkeypatch.setenv('AEDELGARD_DOTENV', str(tmp_path / '.env'))
    monkeypatch.setenv('AGENT_PROVIDER', 'local')
    from harness import local_keyring as lk
    lk.save(tmp_path / '.env', {'local': {'base_url': 'http://localhost:11434/v1', 'model': 'small-fixture'}, '_active': 'local'})
    monkeypatch.setattr('harness.providers.make_provider', lambda vendor: SimpleNamespace(name=vendor))
    agent = SimpleNamespace(model='small-fixture', provider=SimpleNamespace(name='local'),
                            context_window=32000, history_token_budget=22400)
    app = create_tower(agent=agent, scheduler=None)
    app.config['TESTING'] = True
    return app.test_client()


def test_catalogue_latency_reaches_the_picker(setup):
    rows = {m['id']: m for m in setup.get('/api/model').json['models']}
    assert rows['cached']['latency'] == 'high'
    assert rows['plain']['latency'] is None


def test_picker_sorts_by_job_and_remembers(setup):
    from playwright.sync_api import sync_playwright
    client = setup
    errors = []

    def dispatch(route):
        req = route.request
        parsed = urlsplit(req.url)
        if parsed.hostname != 'body.test':
            route.abort()
            return
        if parsed.path == '/chat':
            from flask import render_template
            with client.application.test_request_context('/chat'):
                html = render_template('chat.html')
            route.fulfill(status=200, content_type='text/html', body=html)
            return
        if parsed.path.startswith('/static/'):
            r = client.get(parsed.path)
            route.fulfill(status=r.status_code, content_type=r.content_type, body=r.get_data())
            return
        if parsed.path == '/api/model':
            r = client.get('/api/model')
            route.fulfill(status=200, content_type='application/json', body=r.get_data())
            return
        route.fulfill(status=200, content_type='application/json', body='{}')

    order = "[...document.querySelectorAll('#modelPicker .mp-row')].map(r=>r.dataset.id)"
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 1400, 'height': 900})
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.route('**/*', dispatch)
        page.goto('http://body.test/chat')
        page.locator('#brainPill').click()
        page.wait_for_function("document.querySelectorAll('#modelPicker .mp-row').length===3")
        page.locator('.mp-sort[data-sort="cost"]').click()
        assert page.evaluate(order) == ['plain', 'cached', 'small-fixture']
        page.locator('.mp-sort[data-sort="cache"]').click()
        assert page.evaluate(order) == ['cached', 'plain', 'small-fixture']
        # Catalogue latency beats the tier guess: "cached" is micro but slow.
        page.locator('.mp-sort[data-sort="speed"]').click()
        assert page.evaluate(order) == ['plain', 'small-fixture', 'cached']
        page.locator('.mp-sort[data-sort="context"]').click()
        assert page.evaluate(order) == ['cached', 'plain', 'small-fixture']
        page.reload()
        page.locator('#brainPill').click()
        page.wait_for_function("document.querySelectorAll('#modelPicker .mp-row').length===3")
        assert page.locator('.mp-sort[aria-pressed="true"]').get_attribute('data-sort') == 'context'
        assert page.locator('#brainDrop').bounding_box()['width'] > 800
        browser.close()
    assert errors == []
