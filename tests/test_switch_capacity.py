"""Capacity/retention parity at boot and model change; no real keys or network."""
import io
import json
from types import SimpleNamespace
import pytest
from tower.app import create_tower

@pytest.fixture
def setup(monkeypatch, tmp_path):
    import os
    monkeypatch.setattr(os, "environ", dict(os.environ))
    catalogue = {'models': [
        {'id': 'large-fixture', 'provider': 'local', 'context_window': 1000000},
        {'id': 'small-fixture', 'provider': 'local', 'context_window': 32000},
        {'id': 'remote-fixture', 'provider': 'anthropic', 'context_window': 200000}]}
    monkeypatch.setattr('urllib.request.urlopen', lambda *a, **kw: io.BytesIO(json.dumps(catalogue).encode()))
    monkeypatch.setenv('AEDELGARD_DOTENV', str(tmp_path / '.env'))
    monkeypatch.setenv('AGENT_PROVIDER', 'local')
    monkeypatch.delenv('AGENT_HISTORY_TOKEN_BUDGET', raising=False)
    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    monkeypatch.delenv('AEDELGARD_AEDK', raising=False)
    from harness import local_keyring as lk
    lk.save(tmp_path / '.env', {'local': {'base_url': 'http://localhost:11434/v1', 'model': 'small-fixture'}, '_active': 'local'})
    monkeypatch.setattr('harness.providers.make_provider', lambda vendor: SimpleNamespace(name=vendor))
    agent = SimpleNamespace(model='small-fixture', provider=SimpleNamespace(name='local'),
                            context_window=1000000, history_token_budget=150000)
    app = create_tower(agent=agent, scheduler=None)
    app.config['TESTING'] = True
    return app.test_client(), agent

def test_boot_reconciles_budget(setup):
    client, agent = setup
    assert agent.context_window == 32000
    assert agent.history_token_budget == 22400

def test_switch_large_then_small_reconciles_budget(setup):
    client, agent = setup
    assert client.post('/api/model', json={'id': 'large-fixture'}).json['ok']
    assert agent.history_token_budget == 150000
    assert client.post('/api/model', json={'id': 'small-fixture'}).json['ok']
    assert agent.context_window == 32000
    assert agent.history_token_budget == 22400

def test_retired_provider_does_not_grant_credentials(setup):
    client, agent = setup
    agent.provider = SimpleNamespace(name='aedelgard')
    rows = client.get('/api/model').json['models']
    assert not next(m for m in rows if m['id'] == 'remote-fixture')['key_present']
    response = client.post('/api/model', json={'id': 'remote-fixture'})
    assert response.status_code == 409
    assert not response.json['ok']
    assert agent.model == 'small-fixture'
    assert agent.provider.name == 'aedelgard'

def test_failed_replace_preserves_live_and_disk(setup, monkeypatch, tmp_path):
    import os
    client, agent = setup
    path = tmp_path / '.env'
    path.write_text('AGENT_PROVIDER=local\nAGENT_MODEL=small-fixture\n')
    monkeypatch.setenv('AGENT_MODEL', 'small-fixture')
    before = path.read_bytes()
    def fail(*args):
        raise OSError('simulated disk failure')
    monkeypatch.setattr('os.replace', fail)
    response = client.post('/api/model', json={'id': 'large-fixture'})
    assert response.status_code == 500
    assert not response.json['ok']
    assert path.read_bytes() == before
    assert agent.model == os.environ['AGENT_MODEL'] == 'small-fixture'
    assert agent.context_window == 32000
    assert agent.history_token_budget == 22400

def test_active_turn_refuses_switch(setup):
    client, agent = setup
    agent._running_turns = {'running'}
    assert client.post('/api/model', json={'id': 'large-fixture'}).status_code == 409
    assert agent.model == 'small-fixture'

def test_restart_uses_committed_ring_not_stale_env(setup, tmp_path):
    from harness import local_keyring as lk
    client, agent = setup
    assert client.post('/api/model', json={'id': 'large-fixture'}).json['ok']
    env = {'AGENT_MODEL': 'stale', 'AGENT_MODEL_FALLBACKS': 'stale:brain'}
    assert lk.hydrate_startup(tmp_path / '.env', env)
    assert env['AGENT_PROVIDER'] == 'local'
    assert env['AGENT_MODEL'] == 'large-fixture'
    assert env['AGENT_MODEL_FALLBACKS'] == ''

def test_constructor_failure_preserves_ring_and_selection(setup, tmp_path, monkeypatch):
    from harness import local_keyring as lk
    client, agent = setup
    before = (tmp_path / lk.RING_NAME).read_bytes()
    def fail(*args):
        raise ValueError('constructor failure')
    monkeypatch.setattr('harness.providers.make_provider', fail)
    assert client.post('/api/model', json={'id': 'large-fixture'}).status_code == 500
    assert (tmp_path / lk.RING_NAME).read_bytes() == before
    assert agent.model == 'small-fixture'

def test_cross_vendor_uses_sealed_key_and_restores_on_restart(setup, tmp_path, monkeypatch):
    from harness import local_keyring as lk
    client, agent = setup
    ring = lk.load(tmp_path / '.env')
    ring['anthropic'] = {'key': 'synthetic-key', 'model': 'old'}
    lk.save(tmp_path / '.env', ring)
    response = client.post('/api/model', json={'id': 'remote-fixture'})
    assert response.json['ok'], response.json
    assert agent.provider.name == 'anthropic'
    env = {}
    lk.hydrate_startup(tmp_path / '.env', env)
    assert env['ANTHROPIC_API_KEY'] == 'synthetic-key'
    assert env['AGENT_MODEL'] == 'remote-fixture'
    assert env['AGENT_PROVIDER'] == 'anthropic'
    assert not (tmp_path / '.env').exists()

def test_success_then_restart_strips_conflicting_env_file(setup, tmp_path):
    """A conflicting .env can no longer survive a switch: the mirrors are
    removed, leaving only what the file is good at. (Before 2026-11-07 the
    file was deliberately left disagreeing, and boot warned about it forever.)"""
    from harness import local_keyring as lk
    client, agent = setup
    envpath = tmp_path / '.env'
    envpath.write_text('TOWER_PORT=8080\nAGENT_MODEL=wrong\nAGENT_PROVIDER=gemini\n')
    assert client.post('/api/model', json={'id': 'large-fixture'}).json['ok']
    assert envpath.read_text() == 'TOWER_PORT=8080\n'
    env = {'AGENT_MODEL': 'wrong', 'AGENT_PROVIDER': 'gemini'}
    lk.hydrate_startup(envpath, env)
    assert (env['AGENT_MODEL'], env['AGENT_PROVIDER']) == ('large-fixture', 'local')

def test_switch_waits_for_selection_lock(setup):
    import threading
    from harness.model_selection import SELECTION_LOCK
    client, agent = setup
    finished = threading.Event()
    def switch():
        client.post('/api/model', json={'id': 'large-fixture'})
        finished.set()
    with SELECTION_LOCK:
        worker = threading.Thread(target=switch)
        worker.start()
        assert not finished.wait(.05)
        assert agent.model == 'small-fixture'
    worker.join(3)
    assert finished.is_set()
    assert agent.model == 'large-fixture'

def test_catalogue_preserves_local_and_labels_configuration(setup):
    client, agent = setup
    rows = client.get('/api/model').json['models']
    assert next(m for m in rows if m['id']=='small-fixture')['availability']=='configured'
    assert next(m for m in rows if m['id']=='remote-fixture')['availability']=='needs_configuration'

def test_setup_and_picker_share_model_ids(setup, monkeypatch):
    """The setup wizard and the /api/model picker must offer the SAME models.

    Intent, not shape: the wizard's model entries now also carry modality
    (features/capability_profile), tier, cost and context (2026-09-23), so the
    literal-equality assertion was widened to the property that actually
    matters — the two surfaces name the same anthropic model ids."""
    client, _ = setup
    monkeypatch.setattr('httpx.get', lambda *a, **kw: (_ for _ in ()).throw(OSError('offline')))
    cards = client.get('/api/setup/palantir').json['providers']
    wizard_ids = [m['id'] for m in next(p for p in cards if p['id']=='anthropic')['models']]
    picker_ids = [m['id'] for m in client.get('/api/model').json['models']
                  if m.get('provider') == 'anthropic']
    assert wizard_ids == ['remote-fixture']
    assert set(wizard_ids) == set(picker_ids), (wizard_ids, picker_ids)

def test_refresh_failure_preserves_catalogue_and_model(setup, monkeypatch):
    client, agent = setup
    before = client.get('/api/model').json['models']
    monkeypatch.setattr('urllib.request.urlopen', lambda *a, **kw: (_ for _ in ()).throw(OSError('offline')))
    result = client.post('/api/models/refresh').json
    assert not result['ok']
    assert result['models'] == before
    assert agent.model == 'small-fixture'

def test_refresh_adds_unsupported_and_retains_local_without_switch(setup, monkeypatch):
    client, agent = setup
    monkeypatch.setattr('urllib.request.urlopen', lambda *a, **kw: io.BytesIO(json.dumps(
        {'models':[{'id':'nova-fixture','provider':'bedrock','context_window':300000}]}).encode()))
    result = client.post('/api/models/refresh').json
    assert result['ok']
    rows = result['models']
    assert next(m for m in rows if m['id']=='nova-fixture')['selectable'] is False
    assert next(m for m in rows if m['id']=='small-fixture')['availability']=='configured'
    assert agent.model == 'small-fixture'
    assert agent.context_window == 32000

def test_duplicate_model_ids_require_provider(setup, monkeypatch):
    client, agent = setup
    monkeypatch.setattr('urllib.request.urlopen', lambda *a, **kw: io.BytesIO(json.dumps(
        {'models':[{'id':'same','provider':'google','context_window':64000},
                   {'id':'same','provider':'anthropic','context_window':128000}]}).encode()))
    client.post('/api/models/refresh')
    response=client.post('/api/model',json={'id':'same'})
    assert response.status_code==409
    assert 'ambiguous' in response.json['error']
    assert agent.model=='small-fixture'

def test_provider_pair_selects_own_capacity(setup, monkeypatch, tmp_path):
    from harness import local_keyring as lk
    client, agent = setup
    ring=lk.load(tmp_path/'.env');ring['anthropic']={'key':'synthetic'};lk.save(tmp_path/'.env',ring)
    monkeypatch.setattr('urllib.request.urlopen',lambda *a,**kw:io.BytesIO(json.dumps(
        {'models':[{'id':'same','provider':'google','context_window':64000},
                   {'id':'same','provider':'anthropic','context_window':128000}]}).encode()))
    client.post('/api/models/refresh')
    response=client.post('/api/model',json={'id':'same','provider':'anthropic'})
    assert response.json['ok']
    assert agent.provider.name=='anthropic'
    assert agent.context_window==128000

def test_offline_cold_start_uses_last_good_cache(setup, monkeypatch):
    client, agent = setup
    monkeypatch.setattr('urllib.request.urlopen',lambda *a,**kw:(_ for _ in ()).throw(OSError('offline')))
    second=create_tower(agent=agent, scheduler=None).test_client()
    data=second.get('/api/model').json
    assert data['catalogue']['source']=='cached'
    assert any(m['id']=='remote-fixture' for m in data['models'])
    assert agent.model=='small-fixture'

def test_empty_refresh_keeps_cache_bytes(setup, tmp_path, monkeypatch):
    client,_=setup
    cache=tmp_path/'aedelsten-catalogue.json'
    before=cache.read_bytes()
    monkeypatch.setattr('urllib.request.urlopen',lambda *a,**kw:io.BytesIO(b'{"models":[]}'))
    assert not client.post('/api/models/refresh').json['ok']
    assert cache.read_bytes()==before

def test_catalogue_browser_refresh_and_provider_highlight(setup, monkeypatch):
    from playwright.sync_api import sync_playwright
    from urllib.parse import urlsplit
    client,agent=setup
    errors=[]
    def dispatch(route):
        req=route.request; parsed=urlsplit(req.url)
        if parsed.hostname!='body.test':
            route.abort();return
        if parsed.path=='/chat':
            from flask import render_template
            with client.application.test_request_context('/chat'):
                html=render_template('chat.html')
            route.fulfill(status=200,content_type='text/html',body=html);return
        if parsed.path.startswith('/static/'):
            r=client.get(parsed.path)
            route.fulfill(status=r.status_code,content_type=r.content_type,body=r.get_data());return
        if parsed.path in ('/api/model','/api/models/refresh'):
            r=client.open(parsed.path,method=req.method,data=req.post_data,content_type=req.headers.get('content-type'))
            route.fulfill(status=r.status_code,content_type='application/json',body=r.get_data());return
        route.fulfill(status=200,content_type='application/json',body='{}')
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True,args=['--no-sandbox'])
        page=browser.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
        page.route('**/*',dispatch);page.goto('http://body.test/chat')
        page.locator('#brainPill').click()
        page.wait_for_function("document.querySelector('#catalogueStatus').textContent.includes('aedelsten')")
        assert page.locator('.mp-row.active').count()==1
        assert page.locator('.mp-row.active').get_attribute('data-id')=='small-fixture'
        monkeypatch.setattr('urllib.request.urlopen',lambda *a,**kw:(_ for _ in ()).throw(OSError('offline')))
        page.locator('#refreshCatalogue').click()
        page.wait_for_function("document.querySelector('#catalogueStatus').textContent.includes('refresh unavailable')")
        assert page.locator('#refreshCatalogue').is_enabled()
        assert agent.model=='small-fixture'
        browser.close()
    assert not errors, errors

def test_explicit_capacity_wins_at_boot_and_switch(setup, monkeypatch):
    client, agent = setup
    monkeypatch.setenv('AGENT_CONTEXT_WINDOW','16000')
    second=create_tower(agent=agent,scheduler=None).test_client()
    assert agent.context_window==16000
    assert agent.history_token_budget==11200
    assert second.post('/api/model',json={'id':'large-fixture','provider':'local'}).json['ok']
    assert agent.context_window==16000

def test_provider_discovery_wins_over_catalogue(setup, monkeypatch):
    from harness import agent as ag
    client,agent=setup
    monkeypatch.setitem(ag._PROVIDER_CONTEXT_WINDOWS,('local','small-fixture'),18000)
    create_tower(agent=agent,scheduler=None)
    assert agent.context_window==18000
    assert agent.history_token_budget==12600


# ── Regression guard: model switch on a CLOUD-ring body (2026-09-23) ────────
# Field case: already on an Anthropic key, tried to switch to
# Opus 5.5, and was bounced to /keys where nothing could be done (the key WAS
# attached) and there was no way back to chat. Root cause: /api/model read only
# the LOCAL ring and refused outright when local_keyring.enc was absent — but a
# cloud-connected body keeps its provider keys in the CLOUD ring (keyring.enc,
# sealed under the aedk). The picker therefore reported key_present=False for a
# key that was plainly attached, and _catalogue_view disagreed with /keys.

def test_model_switch_works_on_a_cloud_ring_body(tmp_path, monkeypatch):
    """A body whose provider key lives in the CLOUD ring must be able to switch
    models: the picker must see the key, and POST /api/model must persist to
    the cloud ring (not the local one)."""
    import io, json, os
    from types import SimpleNamespace
    from harness import keyring as kr, local_keyring as lk
    from tower.app import create_tower

    monkeypatch.setattr(os, "environ", dict(os.environ))
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AEDELGARD_AEDK", "aedk_cloud_ring_test")
    monkeypatch.setenv("AGENT_PROVIDER", "anthropic")
    catalogue = {'models': [{'id': 'claude-opus-5-5', 'provider': 'anthropic',
                             'context_window': 1000000}]}
    monkeypatch.setattr('urllib.request.urlopen',
                        lambda *a, **kw: io.BytesIO(json.dumps(catalogue).encode()))
    monkeypatch.setattr('harness.providers.make_provider',
                        lambda vendor: SimpleNamespace(name=vendor))

    # The key sits in the CLOUD ring ONLY. No local ring exists.
    ring = kr.set_key({}, 'anthropic', 'sk-ant-cloud-ring-key')
    ring = kr.set_active(ring, 'anthropic')
    kr.save(tmp_path / '.env', 'aedk_cloud_ring_test', ring)
    assert not lk.exists(tmp_path / '.env'), "precondition: no local ring"

    agent = SimpleNamespace(model='claude-sonnet-4-6',
                            provider=SimpleNamespace(name='anthropic'),
                            context_window=1000000, history_token_budget=150000,
                            _running_turns=set())
    app = create_tower(agent=agent, scheduler=None)
    app.config['TESTING'] = True
    client = app.test_client()

    # 1. The picker must SEE the cloud-ring key (the bug reported False).
    rows = client.get('/api/model').json['models']
    anth = next(m for m in rows if m['id'] == 'claude-opus-5-5')
    assert anth['key_present'] is True, "cloud-ring key invisible to the picker"

    # 2. The switch must SUCCEED (the bug returned 409 → /keys dead-end).
    r = client.post('/api/model', json={'id': 'claude-opus-5-5', 'provider': 'anthropic'})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()['ok'] is True
    assert agent.model == 'claude-opus-5-5'

    # 3. It must have persisted into the CLOUD ring, not a phantom local one.
    back = kr.load(tmp_path / '.env', 'aedk_cloud_ring_test')
    assert back['anthropic']['model'] == 'claude-opus-5-5'
    assert not lk.exists(tmp_path / '.env'), "must not fabricate a local ring"
