"""Berget AI as a first-party brain door (api.berget.ai, OpenAI-compatible).

Berget is a Swedish, EU-hosted inference provider. The catalogue (Palantír)
lists its models as `berget:<model id>` (several of the same open models are
also served by other routes, so the route is part of the catalogue id); this
body thinks on them with the user's own BERGET_API_KEY. The provider strips
the `berget:` prefix before calling the API.
"""
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import providers as P
from harness import keyring as kr


@pytest.fixture
def clean_env(monkeypatch):
    for k in ("BERGET_API_KEY", "BERGET_MODEL", "BERGET_BASE_URL",
              "AGENT_MODEL_FALLBACKS", "AGENT_PROVIDER"):
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


def test_registry_knows_berget():
    assert P._REGISTRY["berget"] is P.BergetProvider
    assert issubclass(P.BergetProvider, P.OpenAIProvider)


def test_make_provider_builds_berget(clean_env):
    clean_env.setenv("BERGET_API_KEY", "test-key")
    p = P.make_provider("berget")
    assert isinstance(p, P.BergetProvider)
    assert p.name == "berget"
    assert p.base_url.rstrip("/") == "https://api.berget.ai/v1"
    assert p.default_model == "google/gemma-4-31B-it"


def test_model_and_base_from_env(clean_env):
    clean_env.setenv("BERGET_API_KEY", "test-key")
    clean_env.setenv("BERGET_MODEL", "moonshotai/Kimi-K3")
    clean_env.setenv("BERGET_BASE_URL", "https://eu.example/v1")
    p = P.BergetProvider()
    assert p.default_model == "moonshotai/Kimi-K3"
    assert p.base_url.rstrip("/") == "https://eu.example/v1"


def test_missing_key_fails_loudly(clean_env):
    with pytest.raises(RuntimeError, match="BERGET_API_KEY"):
        P.BergetProvider()


def test_boot_requirement_is_the_berget_key():
    env_vars, hint = P.provider_requirements("berget")
    assert env_vars == ("BERGET_API_KEY",)
    assert "berget" in hint.lower()


def test_catalogue_prefix_is_stripped_before_the_api_call():
    p = P.BergetProvider(api_key="test-key")
    assert p._pick_model("berget:google/gemma-4-31B-it") == "google/gemma-4-31B-it"
    assert p._pick_model("moonshotai/Kimi-K3") == "moonshotai/Kimi-K3"


@pytest.mark.parametrize("mid,sees", [
    ("berget:google/gemma-4-31B-it", True),
    ("google/gemma-4-31B-it", True),
    ("berget:moonshotai/Kimi-K3", True),
    ("berget:zai-org/GLM-5.3-Flash", True),
    ("berget:Qwen/Qwen3.8-27B-FP8", True),
    ("berget:mistralai/Mistral-Small-3.2-24B-Instruct-2506", False),
    ("berget:some/unknown-model", False),
])
def test_vision_gate_is_per_model(mid, sees):
    p = P.BergetProvider(api_key="test-key")
    assert p._supports_vision_for(mid) is sees


def test_berget_is_a_reserved_brain_slot():
    from harness import capabilities as cap
    assert "berget" in kr.PROVIDER_SLOTS
    assert cap.is_reserved("berget")
    entry = next(e for e in kr._FALLBACK_MANIFEST["provider_keys"] if e["id"] == "berget")
    assert entry["status"] == "live"
    assert entry.get("kind") == "provider"
    assert "key" in entry.get("fields", []) and "model" in entry.get("fields", [])
    assert "Sweden" in entry["label"] or "SE" in entry["label"] or "EU" in entry["label"]


def test_keyring_hydrates_berget():
    data = {"_active": "berget",
            "berget": {"key": "k-bg", "model": "berget:moonshotai/Kimi-K3"}}
    env = {}
    kr.hydrate_process_env(data, env)
    assert env["AGENT_PROVIDER"] == "berget"
    assert env["BERGET_API_KEY"] == "k-bg"
    assert env["BERGET_MODEL"] == "berget:moonshotai/Kimi-K3"


def test_brain_env_lines_for_berget():
    data = {"_active": "berget",
            "berget": {"key": "k-bg", "model": "google/gemma-4-31B-it"}}
    lines = kr.brain_env_lines(data, "aedk-x", "https://hq.example")
    assert lines[0] == "AGENT_PROVIDER=berget"
    assert "BERGET_API_KEY=k-bg" in lines
    assert "BERGET_MODEL=google/gemma-4-31B-it" in lines
    assert "AEDELGARD_AEDK=aedk-x" in lines


def test_tower_routes_berget_models_to_the_berget_slot():
    src = (ROOT / "tower" / "app.py").read_text(encoding="utf-8")
    block = src[src.index("_PROVIDER_TO_REGISTRY = {"):]
    block = block[:block.index("}")]
    assert re.search(r'"berget"\s*:\s*"berget"', block)
    assert '"BERGET_API_KEY"' in src
