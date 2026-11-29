"""One resolver for the aedk + broker: the ring first, the file only as legacy.

Sealed 2026-11-07. Before this, the Tower resolved the aedk in two places, both
falling back to re-reading the plaintext .env file, and the broker default
`https://hq.aedelgard.com` was copy-pasted across six sites. The Keyring Law
says the ring is the source; the file is the way back, read last.
"""
from harness import keyring as kr
from harness import local_keyring as lk

AEDK = "aedk_synthetic_only_not_a_real_key"


def _sealed(tmp_path, ring):
    env_path = tmp_path / ".env"
    env_path.write_text("TOWER_PORT=8080\n", encoding="utf-8")
    lk.save(env_path, ring)
    return env_path


def test_aedk_comes_from_the_ring_when_env_is_empty(tmp_path):
    env_path = _sealed(tmp_path, {"aedelgard": {"key": AEDK}})
    aedk, broker = kr.aedk_and_broker(env_path, {})
    assert aedk == AEDK


def test_aedk_in_the_environment_wins_over_the_ring(tmp_path):
    env_path = _sealed(tmp_path, {"aedelgard": {"key": AEDK}})
    aedk, _ = kr.aedk_and_broker(env_path, {"AEDELGARD_AEDK": "aedk_from_env"})
    assert aedk == "aedk_from_env"


def test_broker_falls_back_to_one_shared_default(tmp_path):
    env_path = _sealed(tmp_path, {"aedelgard": {"key": AEDK}})
    _, broker = kr.aedk_and_broker(env_path, {})
    assert broker == kr.BROKER_DEFAULT


def test_broker_env_overrides_the_default(tmp_path):
    env_path = _sealed(tmp_path, {"aedelgard": {"key": AEDK}})
    _, broker = kr.aedk_and_broker(
        env_path, {"AEDELGARD_BROKER_URL": "https://broker.example"})
    assert broker == "https://broker.example"


def test_legacy_plaintext_file_is_still_read_as_the_way_back(tmp_path):
    """A body mid-migration with no ring yet still boots on its file."""
    env_path = tmp_path / ".env"
    env_path.write_text(f"AEDELGARD_AEDK={AEDK}\n"
                        "AEDELGARD_BROKER_URL=https://legacy.example\n",
                        encoding="utf-8")
    aedk, broker = kr.aedk_and_broker(env_path, {})
    assert aedk == AEDK
    assert broker == "https://legacy.example"


def test_nothing_anywhere_yields_empty_strings_not_an_error(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text("TOWER_PORT=8080\n", encoding="utf-8")
    aedk, broker = kr.aedk_and_broker(env_path, {})
    assert aedk == ""
    assert broker == kr.BROKER_DEFAULT
