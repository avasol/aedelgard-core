"""A multi-vendor door must still offer its models (2026-12-26).

Two defects, one blindness. `_provider_family("nebius")` is None (Nebius is
neither an alias nor a model prefix), and `_family_accepts(None, ...)` accepts
anything. Consequences measured on the live body:
  * a `gemini-3.5-flash-lite` channel pin for a Nebius brain passed the
    cross-vendor guard (`primary_accepts_model` returned True);
  * `channel_models.model_options()` returned 0 models for the primary brain,
    so no channel could be pointed at a model the brain demonstrably runs.
"""
import json

import pytest

from harness import channel_models as cm, tier_routing as tr


@pytest.fixture(autouse=True)
def _catalogue(tmp_path):
    """A miniature catalogue: one nebius row (the brain), one anthropic, one gemini."""
    rows = [{"id": BRAIN, "provider": "nebius", "cost": {"input_per_1m": 0.6, "output_per_1m": 2.4}},
            {"id": "claude-opus-5-6", "provider": "anthropic", "cost": {"input_per_1m": 5.0, "output_per_1m": 25.0}},
            {"id": "gemini-3.5-flash-lite", "provider": "google", "cost": {"input_per_1m": 0.1, "output_per_1m": 0.4}}]
    (tmp_path / "aedelsten-catalogue.json").write_text(json.dumps({"models": rows}), encoding="utf-8")


class _Agent:
    def __init__(self, model, provider, channel_models=None):
        self.model = model
        self.provider = provider
        self.channel_models = channel_models or {}


BRAIN = "deepseek-ai/DeepSeek-V4.1-Flash-1017-fast"


def test_deepseek_has_a_family_and_rejects_a_gemini_pin():
    assert tr.infer_provider_family(BRAIN) == "deepseek"
    # A DeepSeek-labelled provider must not accept a Gemini model...
    assert tr.primary_accepts_model("deepseek", "gemini-3.5-flash-lite") is False
    # ...and must accept its own.
    assert tr.primary_accepts_model("deepseek", BRAIN) is True


def test_unknown_vendor_stays_permissive():
    """The permissive branch is a feature for private endpoints — keep it."""
    assert tr.primary_accepts_model("custom", "gemini-3.5-flash-lite") is True
    assert tr.primary_accepts_model("ollama", "anything-at-all") is True


def test_nebius_offers_its_catalogue_models(tmp_path):
    """`model_options` must not return an empty list for a multi-vendor door."""
    agent = _Agent(BRAIN, "nebius")
    opts, _date = cm.model_options(agent, tmp_path)
    assert [o["id"] for o in opts] == [BRAIN]
    assert opts[0]["provider"] == "nebius"
    assert opts[0]["input_per_1m"] == 0.6


def test_nebius_does_not_offer_another_vendors_models(tmp_path):
    agent = _Agent(BRAIN, "nebius")
    opts, _ = cm.model_options(agent, tmp_path)
    assert all(o["provider"] == "nebius" for o in opts)
    assert not [o for o in opts if o["id"].startswith("gemini")]


def test_family_provider_still_filters_by_family(tmp_path):
    agent = _Agent("claude-opus-5-6", "anthropic")
    opts, _ = cm.model_options(agent, tmp_path)
    assert opts and all(o["provider"] == "anthropic" for o in opts)
