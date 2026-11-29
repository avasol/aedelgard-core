import json
from unittest.mock import patch
import pytest
from harness import local_keyring as lk, cloud_connection as cc

@pytest.fixture
def configured(tmp_path):
    env = tmp_path / '.env'
    ring = {'openai': {'key': 'synthetic-provider'}, '_active': 'openai'}
    lk.save(env, ring)
    lk.write_config(env, ring)
    return env


def test_connect_preserves_local_keys_and_disables_sync_first(configured):
    path = configured
    before = (path.parent / lk.RING_NAME).read_bytes()
    real_write = cc._atomic_write
    writes = []
    def checked_write(p, text):
        writes.append(p.name)
        if p == path:
            assert json.loads((path.parent / 'sync_state.json').read_text())['continuous'] is False
        real_write(p, text)
    env = {}
    with patch.object(cc, '_atomic_write', side_effect=checked_write):
        out = cc.connect(path, 'aedk_synthetic', env=env)
    assert writes == ['sync_state.json', '.env']
    assert not out['memory_transferred']
    assert env['AEDELGARD_AEDK'] == 'aedk_synthetic'
    assert (path.parent / lk.RING_NAME).read_bytes() == before
    assert lk.load(path)['openai']['key'] == 'synthetic-provider'
    assert 'synthetic-provider' not in path.read_text()


def test_failed_sync_disable_cannot_publish_credentials(configured):
    before = configured.read_bytes()
    env = {}
    with patch.object(cc, '_atomic_write', side_effect=OSError('disk failure')):
        with pytest.raises(OSError):
            cc.connect(configured, 'aedk_synthetic', env=env)
    assert configured.read_bytes() == before
    assert not env


def test_other_identity_refused_and_retry_idempotent(configured):
    env = {}
    cc.connect(configured, 'aedk_synthetic', env=env)
    before = configured.read_bytes()
    with pytest.raises(ValueError):
        cc.connect(configured, 'aedk_other', env=env)
    assert configured.read_bytes() == before
    assert cc.connect(configured, 'aedk_synthetic', env=env)['already_connected']
