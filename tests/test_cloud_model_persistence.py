"""Acceptance tests for cloud-ring AGENT_MODEL & fallback hydration (SPEC §2.2)."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import keyring as kr  # noqa: E402


def test_hydrate_process_env_sets_agent_model_overriding_stale_dotenv():
    ring = {
        "_active": "gemini",
        "gemini": {"key": "gem-test-key", "model": "gemini-4-neon"},
        "anthropic": {"key": "sk-ant-test", "model": "claude-opus-5"},
    }
    # Simulate load_dotenv(override=True) having loaded a stale AGENT_MODEL from .env
    env = {"AGENT_MODEL": "stale-default-model", "AGENT_PROVIDER": "anthropic"}
    kr.hydrate_process_env(ring, env_dict=env)
    assert env["AGENT_PROVIDER"] == "gemini"
    assert env["GEMINI_MODEL"] == "gemini-4-neon"
    assert env["AGENT_MODEL"] == "gemini-4-neon"


def test_hydrate_process_env_sets_agent_model_for_local_and_custom_slots():
    local_ring = {
        "_active": "local",
        "local": {"base_url": "http://localhost:11434/v1", "model": "qwen3-coder"},
    }
    env_local = {"AGENT_MODEL": "stale-model"}
    kr.hydrate_process_env(local_ring, env_dict=env_local)
    assert env_local["AGENT_MODEL"] == "qwen3-coder"

    custom_ring = {
        "_active": "custom",
        "custom": {"key": "tok", "base_url": "https://example.invalid/v1", "model": "custom-m1"},
    }
    env_custom = {"AGENT_MODEL": "stale-model"}
    kr.hydrate_process_env(custom_ring, env_dict=env_custom)
    assert env_custom["AGENT_MODEL"] == "custom-m1"


def test_hydrate_process_env_preserves_agent_model_when_slot_has_no_model():
    ring = {"_active": "anthropic", "anthropic": {"key": "sk-ant-test"}}
    env = {"AGENT_MODEL": "claude-opus-5"}
    kr.hydrate_process_env(ring, env_dict=env)
    assert env["AGENT_MODEL"] == "claude-opus-5"


def test_hydrate_process_env_populates_model_fallbacks():
    ring = {
        "_active": "gemini",
        "gemini": {"key": "gem-test-key", "model": "gemini-4-neon"},
        "anthropic": {"key": "sk-ant-test", "model": "claude-opus-5"},
        "_model_fallbacks": "anthropic:claude-opus-5",
    }
    env = {}
    kr.hydrate_process_env(ring, env_dict=env)
    assert env["AGENT_MODEL_FALLBACKS"] == "anthropic:claude-opus-5"

    # Absent _model_fallbacks derives from the remaining attached slots.
    ring_auto = {
        "_active": "gemini",
        "gemini": {"key": "gem-test-key", "model": "gemini-4-neon"},
        "anthropic": {"key": "sk-ant-test", "model": "claude-opus-5"},
    }
    env_auto = {}
    kr.hydrate_process_env(ring_auto, env_dict=env_auto)
    assert "anthropic" in env_auto.get("AGENT_MODEL_FALLBACKS", "")
