"""Wave 6 B1 acceptance tests: domain-separated HKDF auth/vault split in harness/mind_sync.py."""
from __future__ import annotations

import json
from pathlib import Path
import httpx
import pytest

from harness import mind_sync as ms


def test_b1_derive_broker_auth_token_is_domain_separated_from_vault_key():
    aedk = "aedk_test_master_secret_0123456789"
    tok = ms.derive_broker_auth_token(aedk)
    assert isinstance(tok, str) and len(tok) >= 32
    assert tok != aedk
    assert aedk not in tok
    # Deterministic for same aedk, distinct for different aedk
    assert ms.derive_broker_auth_token(aedk) == tok
    assert ms.derive_broker_auth_token("aedk_other_secret") != tok
    # Distinct from vault HKDF derivation
    v1_key = ms._derive_key(aedk, b"0" * 16, ms._HKDF_INFO_V1).hex()
    v2_key = ms._derive_key(aedk, b"0" * 16, ms._HKDF_INFO_V2).hex()
    assert tok != v1_key and tok != v2_key


def test_b1_generate_vault_key_uses_distinct_prefix_and_entropy():
    k1 = ms.generate_vault_key()
    k2 = ms.generate_vault_key()
    assert k1.startswith("aedv_") and k2.startswith("aedv_")
    assert len(k1) >= 40
    assert k1 != k2


def test_b1_mind_sync_client_refuses_vault_key_as_registration_key():
    vk = ms.generate_vault_key()
    with pytest.raises(ValueError, match="(?i)vault|registration|aedv"):
        ms.MindSyncClient(broker_url="https://hq.example.test", aedk=vk)


def test_b1_mind_sync_client_never_sends_vault_key_to_broker_and_seals_with_it(tmp_path: Path):
    aedk = "aedk_broker_auth_only_secret"
    vault_key = ms.generate_vault_key()
    stored_blob = {}
    mint_payloads = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/v1/sessions":
            body = json.loads(req.content)
            mint_payloads.append(body)
            return httpx.Response(200, json={"device_token": "tok-123"})
        if req.url.path == "/v1/sync/mind" and req.method == "PUT":
            stored_blob["bytes"] = req.content
            return httpx.Response(200, json={"ok": True, "size": len(req.content)})
        if req.url.path == "/v1/sync/mind" and req.method == "GET":
            return httpx.Response(200, content=stored_blob["bytes"])
        return httpx.Response(404)

    # Create a tiny mind to push
    mind_dir = tmp_path / "mind"
    (mind_dir / "config").mkdir(parents=True)
    (mind_dir / "config" / "SOUL.md").write_text("Hello world\n", encoding="utf-8")

    client = ms.MindSyncClient(
        broker_url="https://hq.example.test",
        aedk=aedk,
        vault_key=vault_key,
    )
    # Inject mock httpx transport via monkeypatch-free wrapper or httpx.Client patch
    orig_client = httpx.Client

    class _MockClient(orig_client):
        def __init__(self, *a, **kw):
            kw["transport"] = httpx.MockTransport(handler)
            super().__init__(*a, **kw)

    old_cls = httpx.Client
    httpx.Client = _MockClient
    try:
        client.push(mind_dir)
    finally:
        httpx.Client = old_cls

    # Broker MUST NEVER receive vault_key
    assert len(mint_payloads) == 1
    assert mint_payloads[0]["registration_key"] == aedk
    assert vault_key not in json.dumps(mint_payloads)

    # Broker holding only aedk CANNOT unseal the pushed blob!
    blob = stored_blob["bytes"]
    with pytest.raises(Exception):
        ms.unseal_mind(aedk, blob)

    # Local holder with vault_key CAN unseal it!
    plain_zip = ms.unseal_mind(vault_key, blob)
    assert len(plain_zip) > 0


def test_b1_unseal_with_fallback_opens_both_vault_key_and_legacy_aedk_blobs():
    aedk = "aedk_legacy_secret"
    vault_key = ms.generate_vault_key()
    legacy_blob = ms.seal_mind(aedk, b"legacy-mind-bytes")
    split_blob = ms.seal_mind(vault_key, b"split-mind-bytes")

    assert ms.unseal_mind_with_fallback(split_blob, vault_key=vault_key, aedk=aedk) == b"split-mind-bytes"
    assert ms.unseal_mind_with_fallback(legacy_blob, vault_key=vault_key, aedk=aedk) == b"legacy-mind-bytes"
