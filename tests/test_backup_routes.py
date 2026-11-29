from unittest.mock import patch
from tower.app import create_tower
from harness import backup_preferences as bp


def test_preferences_ui_and_api_do_not_contact_cloud(tmp_path, monkeypatch):
    monkeypatch.setenv('AEDELGARD_DOTENV', str(tmp_path / '.env'))
    monkeypatch.delenv('AEDELGARD_AEDK', raising=False)
    c = create_tower(agent=None, scheduler=None).test_client()
    with patch('httpx.get', side_effect=AssertionError('network forbidden')), patch('httpx.post', side_effect=AssertionError('network forbidden')):
        page = c.get('/backup')
        assert page.status_code == 200
        assert b'ZIP is not encrypted' in page.data
        assert b'/api/mind/export' in page.data
        assert c.get('/api/backup/preferences').json['cloud_key_present'] is False
        r = c.post('/api/backup/preferences', json={'mode': 'self_managed', 'reminders_opt_in': True})
        assert r.status_code == 200
        assert not r.json['preference']['reminders_opt_in']
        assert not bp.invitation_due(tmp_path, meaningful_use=True)
        assert not (tmp_path / '.env').exists()
        assert not (tmp_path / 'sync_state.json').exists()


def test_preference_is_not_cloud_connection(tmp_path, monkeypatch):
    monkeypatch.setenv('AEDELGARD_DOTENV', str(tmp_path / '.env'))
    c = create_tower(agent=None, scheduler=None).test_client()
    for payload in ({'mode': 'cloud'}, [], {}):
        assert c.post('/api/backup/preferences', json=payload).status_code == 400
    assert not (tmp_path / bp.NAME).exists()


def test_restore_recovery_routes(tmp_path, monkeypatch):
    monkeypatch.setenv('AEDELGARD_DOTENV', str(tmp_path / '.env'))
    c = create_tower(agent=None, scheduler=None).test_client()

    # Initial status
    status_resp = c.get('/api/backup/restore/status')
    assert status_resp.status_code == 200
    assert status_resp.json['pending_restore'] is False
    assert status_resp.json['rescue_available'] is False

    # Simulate queued restore
    from harness import pending_restore as pr
    (tmp_path / pr.QUEUE).write_bytes(b'dummy-blob')
    assert c.get('/api/backup/restore/status').json['pending_restore'] is True

    # Cancel without confirm flag fails
    assert c.post('/api/backup/restore/cancel', json={}).status_code == 400
    assert (tmp_path / pr.QUEUE).exists()

    # Cancel with confirm flag succeeds
    cancel_resp = c.post('/api/backup/restore/cancel', json={'confirm': True})
    assert cancel_resp.status_code == 200
    assert cancel_resp.json['cancelled'] is True
    assert not (tmp_path / pr.QUEUE).exists()

    # Recover without confirmation phrase fails
    assert c.post('/api/backup/restore/recover', json={'confirm': 'yes'}).status_code == 409

    # Recover with proper confirmation phrase succeeds
    (tmp_path / 'memory').mkdir()
    (tmp_path / 'memory' / 'state.md').write_text('restored')
    from harness.mind_sync import build_mind_zip
    rescue_dir = tmp_path / 'vault_rescue'
    rescue_dir.mkdir()
    (rescue_dir / pr.RESCUE).write_bytes(build_mind_zip(tmp_path))

    rec_resp = c.post('/api/backup/restore/recover', json={'confirm': 'RECOVER FROM RESCUE'})
    assert rec_resp.status_code == 409
    assert (rescue_dir / pr.RESCUE).exists()


def test_cancel_requires_literal_confirmation_without_mutation(tmp_path, monkeypatch):
    from harness import pending_restore as pr
    monkeypatch.setenv('AEDELGARD_DOTENV', str(tmp_path / '.env'))
    c = create_tower(agent=None, scheduler=None).test_client()
    (tmp_path / pr.QUEUE).write_bytes(b'pending')
    for payload in ([1], 'yes', {'confirm': 'false'}, {'confirm': 1}, {}):
        assert c.post('/api/backup/restore/cancel', json=payload).status_code == 400
        assert (tmp_path / pr.QUEUE).read_bytes() == b'pending'
