"""Local /keys lifecycle must never require a subscription or contact sync."""
import json
from unittest.mock import MagicMock, patch
import pytest
from tower.app import create_tower
from harness import local_keyring as lk

@pytest.fixture
def local_client(tmp_path, monkeypatch):
    monkeypatch.delenv('AEDELGARD_AEDK', raising=False)
    monkeypatch.setenv('AEDELGARD_DOTENV', str(tmp_path / '.env'))
    monkeypatch.setenv('AGENT_PROVIDER', 'openai')
    (tmp_path / 'consent.json').write_text(json.dumps({'accepted': True}))
    lk.save(tmp_path / '.env', {'openai': {'key': 'sk-initial'}, '_active': 'openai'})
    app = create_tower(agent=None, scheduler=None)
    app.config['TESTING'] = True
    return app.test_client(), tmp_path


def test_local_read_has_no_network(local_client):
    c, root = local_client
    with patch('httpx.get', side_effect=AssertionError('network forbidden')), \
         patch('httpx.post', side_effect=AssertionError('network forbidden')):
        r = c.get('/api/keys')
    assert r.status_code == 200
    assert r.json['active'] == 'openai'
    assert r.json['local_only']
    assert 'sk-initial' not in r.get_data(as_text=True)


def test_add_select_remove_without_sync(local_client):
    c, root = local_client
    with patch('httpx.get', return_value=MagicMock(status_code=200)), \
         patch('harness.keyring.KeyringSyncClient', side_effect=AssertionError('sync forbidden')):
        r = c.post('/api/keys', json={'id': 'gemini', 'key': 'synthetic-google-key'})
        assert r.status_code == 200, r.json
        assert not r.json['synced']
        r = c.post('/api/keys/active', json={'slot': 'gemini'})
        assert r.status_code == 200, r.json
        assert r.json['active'] == 'gemini'
        assert 'synthetic-google-key' not in (root / '.env').read_text()
        r = c.delete('/api/keys/gemini')
        assert r.status_code == 200, r.json
        # Superseded 2026-11-07: the file no longer carries a selection marker.
        # With no brain on the ring the file names none, and the RING is what
        # reports "unconfigured" (below) — never a string written to a file.
        assert 'AGENT_PROVIDER' not in (root / '.env').read_text()
        assert c.get('/api/keys').json['active'] == 'unconfigured'


def test_no_implicit_relay_or_inline_plaintext(local_client):
    c, root = local_client
    assert c.post('/api/keys/active', json={'slot': 'relay'}).status_code == 400
    assert c.post('/api/keys/inline', json={'key_env': 'OPENAI_API_KEY', 'key': 'sk-plaintext'}).status_code == 409
    assert not (root / '.env').exists()


def test_consent_required_for_mutation(local_client):
    c, root = local_client
    (root / 'consent.json').unlink()
    for path, body in [('/api/keys', {'id': 'openai', 'key': 'sk-new'}),
                       ('/api/keys/active', {'slot': 'openai'})]:
        assert c.post(path, json=body).status_code == 403
    assert c.delete('/api/keys/openai').status_code == 403
    assert lk.load(root / '.env')['openai']['key'] == 'sk-initial'


def test_cloud_credential_does_not_change_local_key_storage(local_client, monkeypatch):
    c, root = local_client
    monkeypatch.setenv('AEDELGARD_AEDK', 'aedk_synthetic-cloud')
    with patch('httpx.get', return_value=MagicMock(status_code=200)), \
         patch('harness.keyring.KeyringSyncClient', side_effect=AssertionError('must not upload provider keys')):
        state = c.get('/api/keys').json
        assert state['aedk_present'] and state['local_keyring']
        assert state['active'] == 'openai'
        r = c.post('/api/keys', json={'id': 'openai', 'key': 'sk-updated-local'})
        assert r.status_code == 200, r.json
        assert not r.json['synced']
        assert lk.load(root / '.env')['openai']['key'] == 'sk-updated-local'
        assert 'sk-updated-local' not in (root / '.env').read_text()
        assert not (root / 'keyring.enc').exists()
        assert c.post('/api/keys/active', json={'slot': 'relay'}).status_code == 400
        assert c.post('/api/aedk', json={'key': 'aedk_other'}).status_code == 409


def test_corrupt_local_ring_never_falls_back_to_cloud_store(local_client, monkeypatch):
    c, root = local_client
    monkeypatch.setenv('AEDELGARD_AEDK', 'aedk_synthetic-cloud')
    (root / lk.RING_NAME).write_bytes(b'corrupt')
    r = c.get('/api/keys')
    assert r.json['error']
    assert not r.json['slots']
    assert not (root / 'keyring.enc').exists()
