"""THE TIDE, T2 — the view in the Tower (docs/SPEC_tide.md, T2).

The page renders ONLY what /api/drone/tide sends; no invented percentage.
"""
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from jinja2 import Template

import _assets


sync_playwright = pytest.importorskip('playwright.sync_api').sync_playwright

TEMPLATE_SRC = (Path(__file__).resolve().parents[1] / 'tower/templates/chat.html').read_text()
HTML = Template(TEMPLATE_SRC).render(body_version='t', shell_version='')

NOW = datetime.now(timezone.utc)


def _iso(sec_ago):
    return (NOW - timedelta(seconds=sec_ago)).isoformat()


def _lane(jid, state, steps, max_steps=40, convoy='convoy-6', silent=None, verdict=None,
          task='work <img src=x onerror=window.__pwned=1>'):
    return {'id': jid, 'convoy': convoy, 'task': task, 'state': state, 'verdict': verdict,
            'steps': steps, 'max_steps': max_steps, 'usd': 0.031, 'started_at': _iso(1682),
            'ended_at': None if state in ('running', 'stalled') else _iso(300),
            'last_activity_at': _iso(silent or 0), 'elapsed_s': 1682, 'silent_s': silent,
            'last_tool': 'run_tests'}


HOLD = (NOW + timedelta(minutes=22)).isoformat()

SNAP = {
    'now': NOW.isoformat(), 'at_work': 2, 'stalled': 1, 'stall_s': 900, 'deadline_s': 2700,
    'groups': [{
        'convoy': 'convoy-6',
        'lanes': [_lane('05dc5c788bec', 'running', 22, silent=9),
                  _lane('eb6a375ebb6d', 'stalled', 12, silent=14 * 60 + 5),
                  _lane('9acdf6be9809', 'finished', 18, verdict='pass')],
        'counts': {'running': 1, 'stalled': 1, 'finished': 1, 'reviewing': 0, 'done': 0},
        'total': 3, 'started_at': _iso(1682), 'elapsed_s': 1682, 'first_ended_at': _iso(300),
        'hold_ends_at': HOLD, 'summary': 'Convoy convoy-6 · 1 of 3 finished · 1 stalled'}],
}

EMPTY = {'now': NOW.isoformat(), 'at_work': 0, 'stalled': 0, 'stall_s': 900,
         'deadline_s': 2700, 'groups': []}


def _open(snaps, wait=900, after=None):
    """Load the Tower with /api/drone/tide answering snaps[0], snaps[1], ... (last repeats).
    A snap of None answers 500."""
    calls = {'n': 0}

    def route(r):
        path = r.request.url.split('http://body.test')[-1].split('?')[0]
        if _assets.serve(r, path):
            return
        if path == '/':
            return r.fulfill(content_type='text/html', body=HTML)
        if path == '/api/drone/tide':
            i = min(calls['n'], len(snaps) - 1)
            calls['n'] += 1
            snap = snaps[i]
            if snap is None:
                return r.fulfill(status=500, content_type='application/json', body='{}')
            return r.fulfill(content_type='application/json', body=json.dumps(snap))
        if path == '/api/drone':
            return r.fulfill(content_type='application/json',
                             body=json.dumps({'selected': {'id': 'flash', 'model': 'deepseek-flash'}}))
        payload = {'history': []} if path == '/api/history' else {}
        return r.fulfill(content_type='application/json', body=json.dumps(payload))

    p = sync_playwright().start()
    browser = None
    try:
        browser = p.chromium.launch(headless=True, args=['--no-sandbox'])
        page = browser.new_page(viewport={'width': 1600, 'height': 1000})
        page.add_init_script('''window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}
          close(){this.readyState=2;}};EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;''')
        page.route('**/*', route)
        page.goto('http://body.test/')
        page.wait_for_timeout(wait)
        if after:
            page.wait_for_timeout(after)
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
    return page, close, calls


FACTS = '''() => {
  const q=(s,r)=>(r||document).querySelector(s), qa=(s,r)=>Array.from((r||document).querySelectorAll(s));
  const chip=q('#tideChip'), tide=q('#tide');
  const lanes=qa('.tide-lane').map(l=>{const c=q('.tide-cells',l);return {
     job:l.dataset.job, state:l.dataset.state,
     cells:qa('.tide-cell',l).length, used:qa('.tide-cell.used',l).length,
     nowIdx:qa('.tide-cell',l).findIndex(x=>x.classList.contains('now')),
     role:c&&c.getAttribute('role'), vnow:c&&c.getAttribute('aria-valuenow'),
     vmax:c&&c.getAttribute('aria-valuemax'), vtext:c&&c.getAttribute('aria-valuetext'),
     meta:(q('.tide-meta',l)||{}).textContent||''};});
  return {
    chipHidden: !chip || chip.hidden, chipText: chip?chip.textContent:'',
    chipInHeading: !!(chip && chip.closest('#headingField')),
    chipAfterPill: !!(chip && q('#dronePill') && (q('#dronePill').compareDocumentPosition(chip) & 4)),
    pillText: (q('#dronePill')||{}).textContent,
    badge: (q('#tideChip .tide-stalled')||{}).textContent||null,
    hairs: qa('#tideChip .tide-hair').length,
    hairWidths: qa('#tideChip .tide-hair-fill').map(h=>h.style.width),
    tideHidden: !tide || tide.hidden || getComputedStyle(tide).display==='none',
    tideRole: tide&&tide.getAttribute('role'), tideLabel: tide&&tide.getAttribute('aria-label'),
    tideBeforeComposer: !!(tide && tide.nextElementSibling && tide.nextElementSibling.classList.contains('composer')),
    tideClass: tide?tide.className:'',
    head: (q('.tide-head')||{}).textContent||'',
    clocks: qa('.tide-clock').length,
    clockW: qa('.tide-clock-fill').map(c=>parseFloat(c.style.width)),
    summary: qa('.tide-summary').map(s=>s.textContent),
    lanes, pwned: !!window.__pwned, imgs: qa('#tide img').length };
}'''


def test_convoy_renders_lanes_cells_and_states():
    page, close, _ = _open([SNAP])
    try:
        # Tide panel starts collapsed to the compact topbar #tideChip by default
        before = page.evaluate(FACTS)
        assert not before['chipHidden'] and before['tideHidden']
        page.click('#tideChip')
        f = page.evaluate(FACTS)
    finally:
        close()
    assert not f['tideHidden'] and f['tideRole'] == 'region' and f['tideLabel'] == 'Drones at work'
    assert f['tideBeforeComposer'], f
    by = {l['job']: l for l in f['lanes']}
    run, stall, fin = by['05dc5c788bec'], by['eb6a375ebb6d'], by['9acdf6be9809']
    assert run['state'] == 'running' and run['cells'] == 40 and run['used'] == 22 and run['nowIdx'] == 22
    assert run['role'] == 'progressbar' and run['vnow'] == '22' and run['vmax'] == '40'
    assert run['vtext'] == 'step 22 of 40, running'
    assert 'step 22 / 40' in run['meta']
    assert stall['state'] == 'stalled' and stall['used'] == 12 and stall['nowIdx'] == -1
    assert 'no activity for 14 min' in stall['meta'] and 'limit 15 min' in stall['meta']
    assert fin['state'] == 'finished' and fin['used'] == 18 and fin['nowIdx'] == -1
    assert 'pass' in fin['meta']
    assert f['summary'] == ['Convoy convoy-6 · 1 of 3 finished · 1 stalled']


def test_head_clock_and_hold_time():
    page, close, _ = _open([SNAP])
    try:
        f = page.evaluate(FACTS)
        hold_local = page.evaluate(
            "(iso)=>{const d=new Date(iso);return String(d.getHours()).padStart(2,'0')+':'+String(d.getMinutes()).padStart(2,'0');}",
            HOLD)
    finally:
        close()
    assert 'convoy-6' in f['head'] and '28:02' in f['head']
    assert ('results held until ' + hold_local) in f['head'], f['head']
    assert f['clocks'] == 1 and all(0 <= w <= 100 for w in f['clockW']), f


def test_chip_counts_badge_and_hairlines():
    page, close, _ = _open([SNAP])
    try:
        f = page.evaluate(FACTS)
    finally:
        close()
    assert not f['chipHidden'] and f['chipAfterPill'], f
    # the signal bar gives the chip its own place; inside the heading picker it covered the brain chip
    assert f['chipInHeading'] is False, f
    assert f['chipText'].strip().startswith('2 at work')
    assert f['badge'] == '1 stalled'
    assert f['hairs'] == 3 and f['hairWidths'] == ['55%', '30%', '45%'], f
    assert 'at work' not in (f['pillText'] or '')  # the drone pill's own text is untouched


def test_empty_hides_chip_and_panel():
    page, close, _ = _open([EMPTY])
    try:
        f = page.evaluate(FACTS)
    finally:
        close()
    assert f['chipHidden'] and f['tideHidden'] and f['lanes'] == []


def test_no_badge_without_stall_and_null_max_steps_draws_no_cells():
    lane = _lane('aaaaaaaaaaaa', 'running', 5, max_steps=None, convoy=None, silent=3)
    snap = dict(EMPTY, at_work=1, groups=[{
        'convoy': None, 'lanes': [lane],
        'counts': {'running': 1, 'stalled': 0, 'finished': 0, 'reviewing': 0, 'done': 0},
        'total': 1, 'started_at': _iso(60), 'elapsed_s': 60, 'first_ended_at': None,
        'hold_ends_at': None, 'summary': 'aaaaaaaaaaaa · running · step 5'}])
    page, close, _ = _open([snap])
    try:
        f = page.evaluate(FACTS)
    finally:
        close()
    assert f['badge'] is None and f['hairWidths'] == ['0%']
    assert 'Solo job' in f['head'] and f['clocks'] == 0
    l = f['lanes'][0]
    assert l['cells'] == 0 and l['vmax'] is None and l['vtext'] == 'step 5, running'


def test_server_strings_never_become_markup():
    page, close, _ = _open([SNAP])
    try:
        f = page.evaluate(FACTS)
    finally:
        close()
    assert not f['pwned'] and f['imgs'] == 0


def test_chip_click_toggles_collapsed():
    page, close, _ = _open([SNAP])
    try:
        initial = page.evaluate("document.getElementById('tide').classList.contains('collapsed')")
        initial_disp = page.evaluate("getComputedStyle(document.getElementById('tide')).display")
        page.click('#tideChip')
        a = page.evaluate("document.getElementById('tide').classList.contains('collapsed')")
        a_disp = page.evaluate("getComputedStyle(document.getElementById('tide')).display")
        page.click('#tideChip')
        b = page.evaluate("document.getElementById('tide').classList.contains('collapsed')")
        b_disp = page.evaluate("getComputedStyle(document.getElementById('tide')).display")
    finally:
        close()
    assert initial is True and initial_disp == 'none'
    assert a is False and a_disp != 'none'
    assert b is True and b_disp == 'none'


def test_polls_every_five_seconds_and_marks_stale_on_failure():
    moved = json.loads(json.dumps(SNAP))
    moved['groups'][0]['lanes'][0]['steps'] = 23
    page, close, calls = _open([SNAP, None, moved], wait=900)
    try:
        page.wait_for_timeout(5600)
        stale = page.evaluate(FACTS)
        page.wait_for_timeout(5200)
        fresh = page.evaluate(FACTS)
    finally:
        close()
    assert 'stale' in stale['tideClass'].split(), stale['tideClass']
    assert {l['job']: l['used'] for l in stale['lanes']}['05dc5c788bec'] == 22  # last render kept
    assert 'stale' not in fresh['tideClass'].split()
    assert {l['job']: l['used'] for l in fresh['lanes']}['05dc5c788bec'] == 23
    assert calls['n'] >= 3


def test_reduced_motion_switches_off_the_pulse():
    starts = [m.end() for m in re.finditer(r'@media\s*\(prefers-reduced-motion:\s*reduce\)', TEMPLATE_SRC)]
    assert any('.tide-cell' in TEMPLATE_SRC[i:i + 600] for i in starts), 'no reduced-motion rule names .tide-cell'
