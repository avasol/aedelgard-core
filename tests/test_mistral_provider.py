"""Mistral as a first-party brain door (api.mistral.ai, OpenAI-compatible).

The catalogue (Palantír) lists Mistral models; this body must be able to
think on them with the user's own MISTRAL_API_KEY: a provider class, a
registry entry, an honest boot requirement, a per-model vision gate, a
keyring slot that hydrates the environment, and a Tower mapping so picking
a Mistral model routes to it instead of failing.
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
    for k in ("MISTRAL_API_KEY", "MISTRAL_MODEL", "MISTRAL_BASE_URL",
              "AGENT_MODEL_FALLBACKS", "AGENT_PROVIDER"):
        monkeypatch.delenv(k, raising=False)
    return monkeypatch


def test_registry_knows_mistral():
    assert "mistral" in P._REGISTRY
    assert P._REGISTRY["mistral"] is P.MistralProvider
    assert issubclass(P.MistralProvider, P.OpenAIProvider)


def test_make_provider_builds_mistral(clean_env):
    clean_env.setenv("MISTRAL_API_KEY", "test-key")
    p = P.make_provider("mistral")
    assert isinstance(p, P.MistralProvider)
    assert p.name == "mistral"
    assert p.base_url.rstrip("/") == "https://api.mistral.ai/v1"
    assert p.default_model == "mistral-medium-latest"


def test_model_and_base_from_env(clean_env):
    clean_env.setenv("MISTRAL_API_KEY", "test-key")
    clean_env.setenv("MISTRAL_MODEL", "codestral-latest")
    clean_env.setenv("MISTRAL_BASE_URL", "https://eu.example/v1")
    p = P.MistralProvider()
    assert p.default_model == "codestral-latest"
    assert p.base_url.rstrip("/") == "https://eu.example/v1"


def test_missing_key_fails_loudly(clean_env):
    with pytest.raises(RuntimeError, match="MISTRAL_API_KEY"):
        P.MistralProvider()


def test_boot_requirement_is_the_mistral_key():
    env_vars, hint = P.provider_requirements("mistral")
    assert env_vars == ("MISTRAL_API_KEY",)
    assert "mistral" in hint.lower()


@pytest.mark.parametrize("mid,sees", [
    ("mistral-medium-latest", True),
    ("mistral-medium-3.5", True),
    ("mistral-small-latest", True),
    ("ministral-8b-latest", True),
    ("codestral-latest", False),
    ("magistral-medium-latest", False),
    ("mistral-code-latest", False),
])
def test_vision_gate_is_per_model(mid, sees):
    p = P.MistralProvider(api_key="test-key")
    assert p._supports_vision_for(mid) is sees


def test_keyring_has_a_mistral_slot():
    assert "mistral" in kr.PROVIDER_SLOTS
    ids = [e["id"] for e in kr._FALLBACK_MANIFEST["provider_keys"]]
    assert "mistral" in ids
    entry = next(e for e in kr._FALLBACK_MANIFEST["provider_keys"]
                 if e["id"] == "mistral")
    assert entry["status"] == "live"
    assert entry.get("kind") == "provider"
    assert "key" in entry.get("fields", []) and "model" in entry.get("fields", [])


def test_keyring_hydrates_mistral():
    data = {"_active": "mistral",
            "mistral": {"key": "k-mis", "model": "mistral-small-latest"}}
    env = {}
    kr.hydrate_process_env(data, env)
    assert env["AGENT_PROVIDER"] == "mistral"
    assert env["MISTRAL_API_KEY"] == "k-mis"
    assert env["MISTRAL_MODEL"] == "mistral-small-latest"


def test_brain_env_lines_for_mistral():
    data = {"_active": "mistral",
            "mistral": {"key": "k-mis", "model": "codestral-latest"}}
    lines = kr.brain_env_lines(data, "aedk-x", "https://hq.example")
    assert lines[0] == "AGENT_PROVIDER=mistral"
    assert "MISTRAL_API_KEY=k-mis" in lines
    assert "MISTRAL_MODEL=codestral-latest" in lines
    assert "AEDELGARD_AEDK=aedk-x" in lines


def test_tower_routes_mistral_models_to_the_mistral_slot():
    src = (ROOT / "tower" / "app.py").read_text(encoding="utf-8")
    block = src[src.index("_PROVIDER_TO_REGISTRY = {"):]
    block = block[:block.index("}")]
    assert re.search(r'"mistral"\s*:\s*"mistral"', block)


def test_tower_fallback_names_a_listed_mistral_model():
    src = (ROOT / "tower" / "app.py").read_text(encoding="utf-8")
    assert "mistral-large-2411" not in src
    assert '"mistral-medium-latest"' in src
