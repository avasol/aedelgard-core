"""The backup the service cannot open (device-made keys).

A regenerated key is made on this machine; the service is told only a token
derived from it. These tests hold the promise the key page makes: the key
never crosses the wire, the backup sealed under it does not open with
anything the service was given, and a service that predates device-made keys
still works (its own key is adopted, and the page says the backup is not
private).
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest  # noqa: E402

from harness import device_key as dk  # noqa: E402
from harness import keyring as kr  # noqa: E402
from harness import mind_sync as ms  # noqa: E402

from test_key_regeneration import (OLD, TENANT, _env_key, broker, kro,  # noqa: E402,F401
                                   legacy)


def test_token_matches_the_cryptography_derivation_and_the_launcher_copy():
    # Loaded by path: the frozen launcher module, and `packaging` on sys.path
    # is the PyPI package of that name.
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "identity_sync_under_test", ROOT / "packaging" / "common" / "identity_sync.py")
    identity_sync = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(identity_sync)
    key = dk.mint()
    assert key.startswith("aedkp_") and len(key) > 40
    assert dk.auth_hex(key) == ms.derive_broker_auth_token(key)
    assert dk.service_token(key) == "aedt_" + ms.derive_broker_auth_token(key)
    assert identity_sync._wire_key(key) == dk.service_token(key)
    assert identity_sync._wire_key(OLD) == OLD


def test_a_service_minted_key_is_sent_as_before():
    assert dk.wire(OLD) == OLD
    assert dk.wire("grk_admin_made_up_0123456789") == "grk_admin_made_up_0123456789"
    assert not dk.is_device_key(OLD)


def test_the_token_opens_nothing():
    key = dk.mint()
    blob = ms.seal_mind(key, b"the whole mind")
    assert ms.unseal_mind(key, blob) == b"the whole mind"
    for given in (dk.service_token(key), dk.auth_hex(key)):
        with pytest.raises(ValueError):
            ms.unseal_mind(given, blob)
    ring = kr.seal_keyring(key, {"anthropic": {"key": "sk-ant-made-up"}})
    with pytest.raises(ValueError):
        kr.unseal_keyring(dk.service_token(key), ring)


def test_regenerate_never_sends_the_new_key_and_the_service_cannot_open_the_backup(kro, legacy, broker):
    dotenv, root = legacy
    out = kro.regenerate(dotenv, root)
    new = _env_key(dotenv)
    assert out["private"] is True and dk.is_device_key(new)
    assert not broker.sent(new)
    assert broker.sent(dk.service_token(new))
    # Everything the service holds for this tenant: the token it was told and
    # the sealed keyring. Neither the token nor the old key opens the keyring.
    stored = broker.tenants[TENANT]["keyring"]["blob"]
    assert kr.unseal_keyring(new, stored)["anthropic"]["key"] == "sk-ant-made-up-attached"
    for given in (dk.service_token(new), OLD):
        with pytest.raises(ValueError):
            kr.unseal_keyring(given, stored)
    # Sign-in from the mind courier sends the token, never the key.
    ms.MindSyncClient(broker_url=broker.url, aedk=new, device_fingerprint="fp").meta()
    assert not broker.sent(new)


def test_a_service_without_device_keys_still_rotates_and_says_so(kro, legacy, broker):
    dotenv, root = legacy
    broker.faults.add("no_device_keys")
    out = kro.regenerate(dotenv, root)
    new = _env_key(dotenv)
    assert new.startswith("aedk_") and new != OLD
    assert out["private"] is False
    assert broker.accepts(new) and not broker.accepts(OLD)


def test_replace_takes_a_device_made_key(kro, legacy, broker):
    dotenv, root = legacy
    kro.regenerate(dotenv, root)
    made = _env_key(dotenv)
    # A machine that still holds the old key adopts the device-made one.
    dotenv.write_text(dotenv.read_text(encoding="utf-8").replace(made, OLD), encoding="utf-8")
    os.environ["AEDELGARD_AEDK"] = OLD
    out = kro.replace(dotenv, root, made)
    assert out["status"] == "replaced"
    assert _env_key(dotenv) == made
    assert not broker.sent(made)


def test_redaction_veils_device_keys_and_tokens():
    from harness.redact import redact_text
    key = dk.mint()
    out, _ = redact_text(f"AEDELGARD_AEDK={key}\ntoken {dk.service_token(key)}")
    assert key not in out and dk.service_token(key) not in out


def test_rotate_retries_with_fresh_device_key_on_409_collision(kro, legacy, broker):
    dotenv, root = legacy
    broker.faults.add("collide_once")
    out = kro.regenerate(dotenv, root)
    new = _env_key(dotenv)
    assert out["private"] is True and dk.is_device_key(new)
    assert not broker.sent(new)
    assert broker.sent(dk.service_token(new))
    rotate_calls = [json.loads(r["body"]) for r in broker.log if r["path"] == "/v1/key/rotate"]
    assert len(rotate_calls) == 2
    assert rotate_calls[0]["new_registration_key"] != rotate_calls[1]["new_registration_key"]


def test_prompt_studio_masks_all_four_key_prefixes():
    from harness.prompt_studio import _mask_secrets
    key = dk.mint()
    tok = dk.service_token(key)
    admin = "grk_" + ("g" * 43)
    issued = "aedk_" + ("k" * 43)
    masked = _mask_secrets(f"{key} {tok} {admin} {issued}")
    for secret in (key, tok, admin, issued):
        assert secret not in masked
