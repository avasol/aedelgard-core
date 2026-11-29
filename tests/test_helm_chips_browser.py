"""Convoy 7, K2 — the header: chips, drone dropdown, thinking level, gear
(docs/SPEC_convoy7.md K2). Real chromium; the page renders only what the API sends."""
import json
from pathlib import Path

import pytest
from jinja2 import Template

import _assets


sync_playwright = pytest.importorskip('playwright.sync_api').sync_playwright

SRC = (Path(__file__).resolve().parents[1] / 'tower/templates/chat.html').read_text()
HTML = Template(SRC).render(body_version='t', shell_version='')

LEVEL = {'level': 'medium', 'budget': 4096, 'levels': ['off', 'low', 'medium', 'high'],
         'source': 'unknown'}
DRONE = {'selected': {'id': 'flash', 'model': 'deepseek-flash <b>x</b>'}, 'running': 2,
         'waiting': 1, 'qualified': True, 'keyed': True}


def _open(level=LEVEL, level_status=200):
    posts = []

    def route(r):
        path = r.request.url.split('http://body.test')[-1].split('?')[0]
        if _assets.serve(r, path):
            return
        if path == '/':
            return r.fulfill(content_type='text/html', body=HTML)
        if path == '/api/thinking/level':
            if r.request.method == 'POST':
                body = json.loads(r.request.post_data or '{}')
                posts.append(body)
                return r.fulfill(content_type='application/json', body=json.dumps(
                    {'ok': True, 'level': body.get('level'), 'budget': 1024}))
            if level_status != 200:
                return r.fulfill(status=level_status, content_type='application/json', body='{}')
            return r.fulfill(content_type='application/json', body=json.dumps(level))
        if path == '/api/thinking':
            return r.fulfill(content_type='application/json', body=json.dumps({'on': False}))
        if path == '/api/drone':
            return r.fulfill(content_type='application/json', body=json.dumps(DRONE))
        payload = {'history': []} if path == '/api/history' else {}
        return r.fulfill(content_type='application/json', body=json.dumps(payload))

    p = sync_playwright().start()
    browser = None
    try:
        browser = p.chromium.launch(headless=True, args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 1600, 'height': 1000})
        page.add_init_script('''window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}
          close(){this.readyState=2;}};EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;''')
        page.set_default_timeout(10000)
        page.route('**/*', route)
        page.goto('http://body.test/')
        page.wait_for_timeout(900)
    except Exception:
        if browser is not None:
            try:
                browser.close()
            except Exception:
                pass
        try:
            p.stop()
        except Exception:
            pass
        raise

    def close():
        browser.close()
        p.stop()
    return page, close, posts


@pytest.fixture
def ui():
    page, close, posts = _open()
    yield page, posts
    close()


# ── chips ───────────────────────────────────────────────────────────────────

def test_brain_and_drone_are_chips(ui):
    page, _ = ui
    for sel in ('#brainPill', '#dronePill'):
        el = page.locator(sel)
        assert 'chip' in (el.get_attribute('class') or '').split()
        assert el.get_attribute('aria-haspopup') == 'true'
        assert el.get_attribute('aria-expanded') in ('false', 'true')
    assert page.evaluate("document.getElementById('dronePill').tagName") == 'BUTTON'


def test_caret_is_css_not_text(ui):
    page, _ = ui
    txt = page.evaluate("document.getElementById('dronePill').textContent")
    assert '▾' not in txt and 'deepseek-flash' in txt
    after = page.evaluate(
        "getComputedStyle(document.getElementById('dronePill'),'::after').content")
    assert after not in ('none', 'normal', '')


def test_drone_dropdown_is_honest_and_closes(ui):
    page, _ = ui
    drop = page.locator('#droneDrop')
    assert drop.get_attribute('role') == 'menu'
    assert not drop.is_visible()
    page.click('#dronePill')
    assert drop.is_visible()
    assert page.locator('#dronePill').get_attribute('aria-expanded') == 'true'
    text = drop.inner_text()
    assert 'deepseek-flash <b>x</b>' in text          # textContent, not markup
    assert 'qualified' in text and 'not qualified' not in text
    assert '2' in text and '1' in text
    assert '/drone' in text
    assert drop.locator('select').count() == 0
    page.keyboard.press('Escape')
    assert not drop.is_visible()
    page.click('#dronePill')
    page.mouse.click(400, 600)
    assert not drop.is_visible()


# ── thinking level ──────────────────────────────────────────────────────────

def test_think_toggle_shows_level(ui):
    page, _ = ui
    t = page.locator('#thinkToggle')
    assert 'Thinking' in t.inner_text() and 'Show thinking' not in t.inner_text()
    assert page.locator('#thinkLevel').inner_text().strip() == 'medium'
    assert 'on' in (t.get_attribute('class') or '').split()


def test_level_menu_lists_offered_levels_and_posts(ui):
    page, posts = ui
    page.click('#aeGear')
    drop = page.locator('#thinkDrop')
    assert drop.is_visible() and drop.get_attribute('role') == 'menu'
    items = drop.locator('[role="menuitemradio"]')
    assert [items.nth(i).get_attribute('data-level') for i in range(items.count())] == \
        ['off', 'low', 'medium', 'high']
    assert drop.locator('[data-level="medium"]').get_attribute('aria-checked') == 'true'
    assert drop.locator('[data-level="low"]').get_attribute('aria-checked') == 'false'
    drop.locator('[data-level="low"]').click()
    page.wait_for_timeout(300)
    assert posts == [{'level': 'low'}]
    assert page.locator('#thinkLevel').inner_text().strip() == 'low'


def test_off_level_clears_on_class():
    page, close, _ = _open(level={'level': 'off', 'budget': 0,
                                  'levels': ['off', 'low'], 'source': 'unknown'})
    try:
        assert 'on' not in (page.locator('#thinkToggle').get_attribute('class') or '').split()
        page.click('#aeGear')
        assert page.locator('#thinkDrop [role="menuitemradio"]').count() == 2
    finally:
        close()


def test_adaptive_brain_offers_auto():
    page, close, _ = _open(level={'level': 'auto', 'budget': 4096,
                                  'levels': ['off', 'auto'], 'source': 'unknown'})
    try:
        page.click('#aeGear')
        auto = page.locator('#thinkDrop [data-level="auto"]')
        assert 'the brain decides' in auto.inner_text()
        assert auto.get_attribute('aria-checked') == 'true'
    finally:
        close()


def test_level_endpoint_down_keeps_old_toggle_usable():
    page, close, _ = _open(level_status=500)
    try:
        t = page.locator('#thinkToggle')
        assert t.is_visible() and t.is_enabled()
        assert 'Thinking' in t.inner_text() and 'Show thinking' not in t.inner_text()
    finally:
        close()


# ── the gear ────────────────────────────────────────────────────────────────

def test_gear_opens_menu_and_lives_in_the_grid(ui):  # SPEC_convoy9 F1.4 amended
    page, _ = ui
    gear = page.locator('#aeGear')
    assert gear.get_attribute('aria-label') == 'Settings'
    assert gear.get_attribute('aria-keyshortcuts') == 'Control+,'
    assert 'Ctrl+,' in (gear.get_attribute('title') or '')
    assert page.evaluate("!!document.getElementById('brainTop').contains(document.getElementById('aeGear'))") is True
    menu = page.locator('#aeMenu')
    assert 'show' not in (menu.get_attribute('class') or '')
    gear.click()
    page.wait_for_timeout(250)
    assert 'show' in (menu.get_attribute('class') or '')
    assert gear.get_attribute('aria-expanded') == 'true'
    assert page.locator('#aeAnchor').get_attribute('aria-expanded') is None


def test_ctrl_comma_toggles_menu_and_escape_closes(ui):
    page, _ = ui
    menu = page.locator('#aeMenu')
    page.keyboard.press('Control+Comma')
    page.wait_for_timeout(250)
    assert 'show' in (menu.get_attribute('class') or '')
    page.keyboard.press('Escape')
    page.wait_for_timeout(250)
    assert 'show' not in (menu.get_attribute('class') or '')
    page.keyboard.press('Control+Comma')
    page.wait_for_timeout(150)
    page.keyboard.press('Control+Comma')
    page.wait_for_timeout(250)
    assert 'show' not in (menu.get_attribute('class') or '')


def test_layout_grid_untouched(ui):
    page, _ = ui
    rows = page.evaluate('''['brainField','droneField','thinkToggle','headingField'].map(
        id=>getComputedStyle(document.getElementById(id)).gridRowStart)''')
    assert rows == ['1', '1', '2', '2']
