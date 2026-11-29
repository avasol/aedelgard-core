"""U5 — THE COMPOSER (docs/SPEC_convoy8.md, U5)."""
import json
from pathlib import Path

import pytest
from jinja2 import Template

import _assets

sync_playwright = pytest.importorskip('playwright.sync_api').sync_playwright

TEMPLATE_SRC = (Path(__file__).resolve().parents[1] / 'tower/templates/chat.html').read_text()
HTML = Template(TEMPLATE_SRC).render(body_version='t', shell_version='')

COMMANDS = {'commands': [
    {'name': 'status', 'arg': None, 'description': 'show status'},
    {'name': 'manifest', 'arg': None, 'description': 'the build ledger'},
    {'name': 'drone', 'arg': 'text', 'description': 'send a task to the drone'},
]}


class _Page:
    def __init__(self, ua=None, height=1000):
        self.posts = []

        def route(r):
            path = r.request.url.split('http://body.test')[-1].split('?')[0]
            if _assets.serve(r, path):
                return
            if path == '/':
                return r.fulfill(content_type='text/html', body=HTML)
            if path == '/api/commands':
                return r.fulfill(content_type='application/json', body=json.dumps(COMMANDS))
            if r.request.method == 'POST':
                self.posts.append(path)
            payload = {'history': []} if path == '/api/history' else {}
            return r.fulfill(content_type='application/json', body=json.dumps(payload))

        self.p = sync_playwright().start()
        self.browser = None
        try:
            self.browser = self.p.chromium.launch(headless=True, args=['--no-sandbox'])
            kw = {'viewport': {'width': 1400, 'height': height}}
            if ua:
                kw['user_agent'] = ua
            self.page = self.browser.new_page(**kw)
            self.page.add_init_script('''window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}
              close(){this.readyState=2;}};EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;''')
            self.page.route('**/*', route)
            self.page.goto('http://body.test/')
            self.page.wait_for_timeout(500)
        except Exception:
            if self.browser is not None:
                try:
                    self.browser.close()
                except Exception:
                    pass
            try:
                self.p.stop()
            except Exception:
                pass
            raise

    def close(self):
        self.browser.close()
        self.p.stop()


@pytest.fixture
def pg():
    p = _Page()
    yield p
    p.close()


def _box(page, sel):
    return page.locator(sel).bounding_box()


def _items(page):
    return page.locator('#slashPick.show .slash-item').count()


# U5.1
def test_order_attach_tools_input_send(pg):
    page = pg.page
    a, t, i, s = (_box(page, x) for x in ('#attachBtn', '#toolsBtn', '#input', '#send'))
    assert a['x'] < i['x'] < t['x'] < s['x']  # SPEC_convoy9 F3 amended
    for b in (a, t, s):  # one row
        assert abs((b['y'] + b['height'] / 2) - (i['y'] + i['height'] / 2)) < i['height']
    assert i['width'] > 3 * (a['width'] + t['width'] + s['width'])


# U5.2
def test_labels_and_targets(pg):
    page = pg.page
    assert page.get_attribute('#attachBtn', 'aria-label') == 'Attach an image'
    tb = page.locator('#toolsBtn')
    assert tb.get_attribute('type') == 'button'
    assert tb.get_attribute('aria-label') == 'Commands'
    assert tb.get_attribute('aria-haspopup') == 'listbox'
    assert tb.get_attribute('aria-keyshortcuts') == 'Control+K'
    assert page.get_attribute('#send', 'aria-label') == 'Send'
    assert 'Enter' in (page.get_attribute('#send', 'title') or '')
    for sel in ('#attachBtn', '#toolsBtn', '#send'):
        b = _box(page, sel)
        assert b['width'] >= 32 and b['height'] >= 32, sel


# U5.3
def test_tools_button_on_empty_input_opens_all_commands(pg):
    page = pg.page
    page.click('#toolsBtn')
    assert _items(page) == 3
    assert page.input_value('#input') == '/'
    assert page.evaluate("document.activeElement.id") == 'input'
    assert page.get_attribute('#toolsBtn', 'aria-expanded') == 'true'
    page.keyboard.type('man')
    assert _items(page) == 1
    page.keyboard.press('Escape')
    assert _items(page) == 0
    assert page.get_attribute('#toolsBtn', 'aria-expanded') == 'false'


def test_ctrl_k_from_anywhere_and_toggles(pg):
    page = pg.page
    page.click('body', position={'x': 700, 'y': 300})
    prevented = page.evaluate('''() => { let p = null;
        document.addEventListener('keydown', e => { if (e.key === 'k') setTimeout(() => { p = e.defaultPrevented; }, 0); }, true);
        window.__p = () => p; return true; }''')
    page.keyboard.press('Control+k')
    page.wait_for_timeout(50)
    assert page.evaluate('window.__p()') is True
    assert _items(page) == 3
    assert page.evaluate("document.activeElement.id") == 'input'
    page.keyboard.press('Control+k')
    assert _items(page) == 0


def test_meta_k_opens_too(pg):
    page = pg.page
    page.keyboard.press('Meta+k')
    assert _items(page) == 3


def test_palette_with_text_keeps_it_and_does_not_send(pg):
    page = pg.page
    page.fill('#input', 'fix the flaky test')
    page.click('#toolsBtn')
    assert _items(page) == 3
    assert page.input_value('#input') == 'fix the flaky test'
    n = len(pg.posts)
    page.locator('#slashPick .slash-item', has_text='/drone').click()
    assert page.input_value('#input') == '/drone fix the flaky test'
    assert _items(page) == 0
    page.wait_for_timeout(200)
    assert len(pg.posts) == n


def test_palette_with_text_keyboard_choice(pg):
    page = pg.page
    page.fill('#input', 'hello there')
    page.keyboard.press('Control+k')
    page.keyboard.press('ArrowDown')
    page.keyboard.press('ArrowDown')
    page.keyboard.press('Enter')
    v = page.input_value('#input')
    assert v.startswith('/') and v.endswith(' hello there') and v != 'hello there'
    assert len(pg.posts) == 0


# U5.4
def test_grows_to_forty_percent_then_scrolls(pg):
    page = pg.page
    h0 = _box(page, '#input')['height']
    assert h0 >= 40
    page.click('#input')
    page.fill('#input', '\n'.join(f'line {i}' for i in range(60)))
    page.dispatch_event('#input', 'input')
    h = _box(page, '#input')['height']
    assert 300 < h <= 420  # 40% of 1000 px, padding allowed
    assert page.evaluate("getComputedStyle(document.getElementById('input')).overflowY") == 'auto'


def test_small_viewport_keeps_180(tmp_path):
    p = _Page(height=360)
    try:
        page = p.page
        page.fill('#input', '\n'.join(f'line {i}' for i in range(40)))
        page.dispatch_event('#input', 'input')
        h = _box(page, '#input')['height']
        assert 170 <= h <= 200  # the 180 px floor, padding allowed
    finally:
        p.close()


def test_returns_to_empty_height_after_send(pg):
    page = pg.page
    h0 = _box(page, '#input')['height']
    page.click('#input')
    for _ in range(8):
        page.keyboard.type('more words')
        page.keyboard.press('Shift+Enter')
    page.keyboard.type('end')
    assert _box(page, '#input')['height'] > h0 + 40
    page.keyboard.press('Enter')
    page.wait_for_timeout(200)
    assert page.input_value('#input') == ''
    assert abs(_box(page, '#input')['height'] - h0) <= 2


def test_one_sizing_helper():
    assert 'Math.min($input.scrollHeight,180)' not in TEMPLATE_SRC
    assert 'Math.min(this.scrollHeight,180)' not in TEMPLATE_SRC


# U5.5
def test_hint_text(pg):
    t = pg.page.inner_text('.hint')
    assert 'Enter to send' in t and 'Shift+Enter for a new line' in t and 'Ctrl+K for commands' in t
    assert 'your memory persists on this machine' in t


def test_hint_on_mac():
    p = _Page(ua='Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 Chrome/120 Safari/537.36')
    try:
        t = p.page.inner_text('.hint')
        assert '⌘K for commands' in t and 'Ctrl+K' not in t
    finally:
        p.close()


# U5.6
def test_unchanged_basics(pg):
    page = pg.page
    assert page.locator('#send').is_disabled()
    page.click('#input')
    page.keyboard.type('/')
    assert _items(page) == 3
    page.keyboard.press('Escape')
    page.fill('#input', '')
    page.keyboard.type('a')
    page.keyboard.press('Shift+Enter')
    page.keyboard.type('b')
    assert page.input_value('#input') == 'a\nb'
    assert not page.locator('#send').is_disabled()
