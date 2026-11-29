"""Wave 6 F5 + B1-sibling acceptance tests for harness/keyring.py."""
from __future__ import annotations

from pathlib import Path

from harness import keyring as kr


AEDK = "aedk_test_keyring_secret_0001"
VAULT_KEY = "aedv_test_local_vault_key_0001"
BROKER = "https://hq.example.test"


def test_f5_rewrite_env_strips_mistral_berget_nebius_and_vault_key(tmp_path: Path):
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "\n".join([
            "TOWER_HOST=127.0.0.1",
            "TOWER_PORT=8080",
            "AGENT_PROVIDER=mistral",
            "MISTRAL_API_KEY=mist-stale-secret",
            "MISTRAL_MODEL=mistral-large",
            "MISTRAL_BASE_URL=https://api.mistral.ai/v1",
            "BERGET_API_KEY=berg-stale-secret",
            "BERGET_MODEL=berget-1",
            "BERGET_BASE_URL=https://api.berget.ai/v1",
            "NEBIUS_API_KEY=neb-stale-secret",
            "NEBIUS_MODEL=nebius-1",
            "NEBIUS_BASE_URL=https://api.studio.nebius.com/v1",
            "AEDELGARD_VAULT_KEY=aedv_must_never_live_in_dotenv",
            "CUSTOM_KEEP_VAR=preserve_me",
        ]) + "\n",
        encoding="utf-8",
    )

    ring = kr.set_active(kr.set_key({}, "anthropic", "sk-ant-fresh"), "anthropic")
    kr.rewrite_env(dotenv, ring, AEDK, BROKER)
    txt = dotenv.read_text(encoding="utf-8")

    assert "CUSTOM_KEEP_VAR=preserve_me" in txt
    assert "ANTHROPIC_API_KEY=sk-ant-fresh" in txt
    for leaked in (
        "MISTRAL_API_KEY", "MISTRAL_MODEL", "MISTRAL_BASE_URL",
        "BERGET_API_KEY", "BERGET_MODEL", "BERGET_BASE_URL",
        "NEBIUS_API_KEY", "NEBIUS_MODEL", "NEBIUS_BASE_URL",
        "AEDELGARD_VAULT_KEY", "aedv_must_never_live_in_dotenv",
    ):
        assert leaked not in txt, f"Stale/forbidden key {leaked} leaked in .env"


def test_f5_hydrate_process_env_exports_role_scoped_openai_organ_key():
    data = {
        "_active": "custom",
        "custom": {"key": "custom-endpoint-key", "base_url": "https://x.example/v1", "model": "m"},
        "openai": {"key": "sk-real-openai-organ-key"},
    }
    env: dict[str, str] = {}
    kr.hydrate_process_env(data, env)
    # Existing contract preserved: active custom brain owns OPENAI_API_KEY
    assert env["OPENAI_API_KEY"] == "custom-endpoint-key"
    # F5: role-scoped organ key preserves real OpenAI key for image gen / council
    assert env["OPENAI_ORGAN_API_KEY"] == "sk-real-openai-organ-key"


def test_f5_hydrate_process_env_exports_vault_key_in_memory_only_not_dotenv():
    data = {"vault_key": {"key": VAULT_KEY}, "_active": "anthropic", "anthropic": {"key": "sk-ant-1"}}
    env: dict[str, str] = {}
    kr.hydrate_process_env(data, env)
    assert env["AEDELGARD_VAULT_KEY"] == VAULT_KEY

    lines = kr.brain_env_lines(data, AEDK, BROKER)
    assert not any("AEDELGARD_VAULT_KEY" in ln or VAULT_KEY in ln for ln in lines)


def test_b1_keyring_sync_client_supports_separate_vault_key():
    client = kr.KeyringSyncClient(broker_url=BROKER, aedk=AEDK, vault_key=VAULT_KEY)
    assert client.vault_key == VAULT_KEY
    assert client._seal_secret == VAULT_KEY
    assert client.aedk == AEDK
