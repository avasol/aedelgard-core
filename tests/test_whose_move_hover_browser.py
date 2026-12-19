"""WHOSE MOVE, ON HOVER (THE CLEAR WINDOW, N3c-2) — operator choice 2026-10-24: (b).

/api/activity already serves next_action {state, owner, counts}. The Tower must
say whose move it is WITHOUT adding a visible line ("bubbles never move layout"):
the answer lives in the HOVER text (title) of BOTH the Brain and Drone pills,
and in one visually-hidden element the pills point at via aria-describedby, so
a screen reader hears what a mouse sees. The pills' visible text never changes.

Mapping (from the record, never guessed from prose):
  next_action.state == waiting_user           -> "Your move"
  state == working, OR brain_busy is true     -> "My move"
  state in (ready, completed)                 -> "Nothing waiting"
  state == interrupted / unknown / missing,
  or /api/activity unreachable                -> "Unknown"
Each pill keeps its own base hover text (brain: the swap explanation; drone:
"worker drone: <model>") with the whose-move line appended on its own line —
neither paint may clobber the other.
"""
import json
from pathlib import Path

import pytest
from jinja2 import Template

import _assets
import _browser_pool


sync_playwright = pytest.importorskip('playwright.sync_api').sync_playwright

HTML = Template((Path(__file__).resolve().parents[1] / 'tower/templates/chat.html')
                .read_text()).render(body_version='t', shell_version='')


def _na(state, owner='none'):
    return {'state': state, 'owner': owner, 'counts': {}}


def _run(activity, *, fail_activity=False):
    """Load the page with a mocked /api/activity; return pill facts."""
    def route(r):
        path = r.request.url.split('http://body.test')[-1].split('?')[0]
        if _assets.serve(r, path):
            return
        if path == '/':
            return r.fulfill(content_type='text/html', body=HTML)
        if path == '/api/activity':
            if fail_activity:
                return r.fulfill(status=500, content_type='application/json', body='{}')
            return r.fulfill(content_type='application/json', body=json.dumps(activity))
        if path == '/api/drone':
            return r.fulfill(content_type='application/json',
                             body=json.dumps({'selected': {'id': 'flash', 'model': 'deepseek-flash'}}))
        if path == '/api/model':
            # Convoy 9 F1.1: an empty /api/model now honestly reads 'brain unknown';
            # this test is about whose-move, so give it a real brain.
            return r.fulfill(content_type='application/json', body=json.dumps(
                {'current': 'claude-test', 'provider': 'anthropic',
                 'models': [{'id': 'claude-test', 'label': 'Claude Test'}]}))
        payload = {'history': []} if path == '/api/history' else {}
        return r.fulfill(content_type='application/json', body=json.dumps(payload))

    with _browser_pool.open_browser_page(args=("--no-sandbox",)) as page:
        page.add_init_script('''window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}
          close(){this.readyState=2;}};EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;''')
        page.route('**/*', route)
        page.goto('http://body.test/')
        page.wait_for_function('''() => {
          const b = document.getElementById('brainPill'), d = document.getElementById('dronePill');
          const re = /Your move|My move|Nothing waiting|Unknown/;
          return !!(b && d && re.test(b.title || '') && re.test(d.title || '')
                    && (d.title || '').includes('worker drone:'));
        }''', timeout=5000)
        return page.evaluate('''() => {
          const b=document.getElementById('brainPill'), d=document.getElementById('dronePill');
          const ref=(el)=>{const id=(el.getAttribute('aria-describedby')||'').split(/\\s+/)
              .map(x=>document.getElementById(x)).find(x=>x); return id?id.textContent:null;};
          return {bt:b.title, dt:d.title, btext:b.textContent, dtext:d.textContent,
                  bdesc:ref(b), ddesc:ref(d)};
        }''')


@pytest.mark.parametrize('activity,expect', [
    ({'brain_busy': False, 'next_action': _na('waiting_user', 'user')}, 'Your move'),
    ({'brain_busy': False, 'next_action': _na('working', 'body')}, 'My move'),
    ({'brain_busy': True, 'next_action': _na('ready')}, 'My move'),
    ({'brain_busy': False, 'next_action': _na('ready')}, 'Nothing waiting'),
    ({'brain_busy': False, 'next_action': _na('completed')}, 'Nothing waiting'),
    ({'brain_busy': False, 'next_action': _na('interrupted', 'unknown')}, 'Unknown'),
    ({'brain_busy': False}, 'Unknown'),
])
def test_whose_move_on_both_pill_hovers(activity, expect):
    f = _run(activity)
    assert expect in f['bt'], f
    assert expect in f['dt'], f
    # screen-reader parity: the pills point at text carrying the same answer
    assert f['bdesc'] and expect in f['bdesc'], f
    assert f['ddesc'] and expect in f['ddesc'], f


def test_activity_unreachable_says_unknown_not_stale():
    f = _run(None, fail_activity=True)
    assert 'Unknown' in f['bt'] and 'Unknown' in f['dt'], f


def test_base_hover_text_preserved_and_visible_text_unchanged():
    f = _run({'brain_busy': False, 'next_action': _na('waiting_user', 'user')})
    assert 'click to swap' in f['bt'].lower() and '/model' in f['bt'], f  # brain's own explanation kept
    assert 'worker drone: deepseek-flash' in f['dt'], f  # paintDrone kept, not clobbered
    for t in (f['btext'], f['dtext']):                 # no visible line, no layout move
        assert 'move' not in t.lower() and 'unknown' not in t.lower(), f
