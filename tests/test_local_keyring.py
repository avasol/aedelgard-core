import pytest
from harness import local_keyring as local, keyring


def test_local_round_trip_without_subscription(tmp_path):
    env = tmp_path / '.env'
    data = {'openai': {'key': 'synthetic-secret'}, '_active': 'openai'}
    path = local.save(env, data)
    assert local.load(env) == data
    assert b'synthetic-secret' not in path.read_bytes()
    assert (tmp_path / local.SECRET_NAME).stat().st_mode & 0o777 == 0o600
    assert path.stat().st_mode & 0o777 == 0o600


def test_missing_secret_never_replaces_ring(tmp_path):
    env = tmp_path / '.env'
    path = local.save(env, {'test': 'original'})
    before = path.read_bytes()
    (tmp_path / local.SECRET_NAME).unlink()
    with pytest.raises(ValueError):
        local.save(env, {})
    assert path.read_bytes() == before
    assert not (tmp_path / local.SECRET_NAME).exists()


def test_migration_preserves_legacy_and_rejects_wrong_key(tmp_path):
    env = tmp_path / '.env'
    data = {'anthropic': {'key': 'synthetic-only'}}
    legacy = keyring.save(env, 'test-cloud-key', data)
    before = legacy.read_bytes()
    with pytest.raises(ValueError):
        local.migrate_legacy(env, 'wrong-key')
    assert not (tmp_path / local.RING_NAME).exists()
    assert local.migrate_legacy(env, 'test-cloud-key') == data
    assert local.load(env) == data
    assert legacy.read_bytes() == before
    with pytest.raises(ValueError):
        local.migrate_legacy(env, 'test-cloud-key')


def test_corruption_fails_closed(tmp_path):
    env = tmp_path / '.env'
    path = local.save(env, {'test': 'original'})
    blob = path.read_bytes()
    path.write_bytes(blob[:-1] + bytes([blob[-1] ^ 1]))
    with pytest.raises(ValueError):
        local.load(env)


def test_local_secrets_excluded_from_mind_export():
    from harness.mind_sync import _EXCLUDE_NAMES
    assert {local.SECRET_NAME, local.RING_NAME} <= _EXCLUDE_NAMES


def test_corrupt_ring_cannot_be_overwritten(tmp_path):
    env = tmp_path / '.env'
    path = local.save(env, {'test': 'original'})
    path.write_bytes(b'corrupt')
    with pytest.raises(ValueError):
        local.save(env, {})
    assert path.read_bytes() == b'corrupt'


def test_config_contains_no_provider_secret(tmp_path):
    env = tmp_path / '.env'
    data = {'openai': {'key': 'synthetic-secret', 'model': 'test-model'}, '_active': 'openai'}
    local.save(env, data)
    local.write_config(env, data)
    assert 'synthetic-secret' not in env.read_text()
    assert 'API_KEY' not in env.read_text()
    assert local.configured(env)
    hydrated = {}
    keyring.hydrate_process_env(local.load(env), hydrated)
    assert hydrated['OPENAI_API_KEY'] == 'synthetic-secret'
