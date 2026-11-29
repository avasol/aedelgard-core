import json
from unittest.mock import patch, MagicMock
import pytest
from tower.app import create_tower
from harness import local_keyring as lk

@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv('AEDELGARD_DOTENV', str(tmp_path / '.env'))
    monkeypatch.setenv('AEDELGARD_AEDK', '')
    monkeypatch.setenv('AEDELGARD_BROKER_URL', '')
    ring = {'openai': {'key': 'synthetic-provider'}, '_active': 'openai'}
    lk.save(tmp_path / '.env', ring)
    lk.write_config(tmp_path / '.env', ring)
    (tmp_path / 'consent.json').write_text(json.dumps({'accepted': True}))
    return create_tower(agent=None, scheduler=None).test_client(), tmp_path


def snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob('*') if p.is_file()}

@pytest.mark.parametrize('occupied', [False, True])
def test_preview_does_not_persist_or_transfer(setup, occupied):
    c, root = setup
    before = snapshot(root)
    with patch('harness.mind_sync.MindSyncClient') as cls:
        cls.return_value.meta.return_value = {'exists': occupied}
        r = c.post('/api/backup/preview', json={'key': 'aedk_synthetic', 'broker': 'https://untrusted.invalid'})
        assert r.status_code == 200, r.json
        assert r.json['remote_exists'] is occupied
        assert not r.json['connected'] and not r.json['key_saved']
        assert cls.call_args.kwargs['broker_url'] == 'https://hq.aedelgard.com'
        cls.return_value.push.assert_not_called()
        cls.return_value.pull.assert_not_called()
    assert snapshot(root) == before
    assert 'aedk_synthetic' not in r.get_data(as_text=True)


def test_preview_failure_redacts_exception_and_changes_nothing(setup):
    c, root = setup
    before = snapshot(root)
    with patch('harness.mind_sync.MindSyncClient') as cls:
        cls.return_value.meta.side_effect = RuntimeError('aedk_synthetic-secret')
        r = c.post('/api/backup/preview', json={'key': 'aedk_synthetic-secret'})
        assert r.status_code == 400
        assert 'aedk_synthetic-secret' not in r.get_data(as_text=True)
    assert snapshot(root) == before


def test_preview_requires_local_consent(setup):
    c, root = setup
    (root / 'consent.json').unlink()
    with patch('harness.mind_sync.MindSyncClient') as cls:
        assert c.post('/api/backup/preview', json={'key': 'aedk_synthetic'}).status_code == 403
        cls.assert_not_called()


def test_connection_route_preserves_ring_and_starts_sync_off(setup, monkeypatch):
    c, root = setup
    ring_before = (root / lk.RING_NAME).read_bytes()
    with patch('harness.mind_sync.MindSyncClient') as cls:
        cls.return_value.meta.return_value = {'exists': True}
        r = c.post('/api/backup/connect', json={'key': 'aedk_route-test',
            'confirm': 'CONNECT WITHOUT TRANSFERRING MEMORY'})
        assert r.status_code == 200, r.json
        assert r.json['remote_exists'] is True
        assert not r.json['memory_transferred']
        cls.return_value.push.assert_not_called()
        cls.return_value.pull.assert_not_called()
    assert (root / lk.RING_NAME).read_bytes() == ring_before
    assert json.loads((root / 'sync_state.json').read_text())['continuous'] is False
    assert 'synthetic-provider' not in (root / '.env').read_text()
    assert 'aedk_route-test' not in r.get_data(as_text=True)
    assert c.get('/api/keys').json['active'] == 'openai'


@pytest.mark.parametrize('metadata', [None, {}, {'exists': 'yes'}])
def test_connection_bad_metadata_changes_nothing(setup, metadata):
    c, root = setup
    before = snapshot(root)
    with patch('harness.mind_sync.MindSyncClient') as cls:
        cls.return_value.meta.return_value = metadata
        r = c.post('/api/backup/connect', json={'key': 'aedk_route-test',
            'confirm': 'CONNECT WITHOUT TRANSFERRING MEMORY'})
        assert r.status_code == 400
    assert snapshot(root) == before


def test_connection_failed_auth_changes_nothing(setup):
    c, root = setup
    before = snapshot(root)
    with patch('harness.mind_sync.MindSyncClient') as cls:
        cls.return_value.meta.side_effect = RuntimeError('auth rejected aedk_route-test')
        r = c.post('/api/backup/connect', json={'key': 'aedk_route-test',
            'confirm': 'CONNECT WITHOUT TRANSFERRING MEMORY'})
        assert r.status_code == 400
        assert 'aedk_route-test' not in r.get_data(as_text=True)
    assert snapshot(root) == before


def test_connection_requires_exact_confirmation(setup):
    c, root = setup
    before = snapshot(root)
    with patch('harness.mind_sync.MindSyncClient') as cls:
        for confirm in (True, 'yes', None):
            assert c.post('/api/backup/connect', json={'key': 'aedk_route-test',
                'confirm': confirm}).status_code == 400
        cls.assert_not_called()
    assert snapshot(root) == before


@pytest.mark.parametrize('choice', ['false', 'true', 1, 0, None, [], {}])
def test_automatic_sync_rejects_non_boolean_choice(setup, monkeypatch, choice):
    c, root = setup
    monkeypatch.setenv('AEDELGARD_AEDK', 'aedk_existing')
    monkeypatch.setenv('AEDELGARD_BROKER_URL', 'https://hq.aedelgard.com')
    before = snapshot(root)
    r = c.post('/api/sync/shadow', json={'continuous': choice})
    assert r.status_code == 400
    assert snapshot(root) == before
