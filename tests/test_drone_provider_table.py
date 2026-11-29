"""THE DRONE FOLLOWS THE STONE — drone provider resolution derives from the
provider table (docs/SPEC_provider_slots.md), not hand-typed lists.

Earned 2026-10-13: the nebius slot existed on the keyring (THE STONE'S DOORS)
but the drone room's own hand tables didn't know it, so onboarding built a
"/models" URL from an empty base and blamed the network. These tests pin the
fix: dialect + base_url for drone candidates come from harness.provider_table,
an unknown-but-tabled OpenAI-dialect provider is drone-eligible with no code
change, and a missing base URL is named as a configuration fault, never a
network error. Pure functions; no test touches the net.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import drone_room, drone_setup as ds, provider_table  # noqa: E402

NEBIUS_URL = "https://api.studio.nebius.ai/v1"


@pytest.fixture(autouse=True)
def _hermetic_table(monkeypatch, tmp_path):
    """No test here may touch the net or share provider_table's on-disk cache.

    Without this, row() live-fetches Aedelsten and writes its cache beside the
    shared test .env, poisoning later tests (test_honest_dial's no-net patch).
    The PINNED table alone must carry these tests — nebius is pinned.
    """
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    def _no_net():
        raise OSError("no network in unit tests")
    monkeypatch.setattr(provider_table, "_default_fetch", _no_net)


# ── nebius: the wound that earned this file ────────────────────────────────
def test_nebius_candidate_carries_table_base_url_and_dialect():
    ring = {"nebius": {"key": "nb-secret"}}
    c = {x["source"]: x for x in ds.drone_candidates(ring, aedk_present=False)}
    assert "nebius" in c, "an attached nebius key must yield a drone candidate"
    assert c["nebius"]["dialect"] == "openai"
    assert c["nebius"]["base_url"] == NEBIUS_URL


def test_nebius_candidate_never_carries_the_key():
    ring = {"nebius": {"key": "nb-secret"}}
    c = ds.drone_candidates(ring, aedk_present=False)
    assert "nb-secret" not in json.dumps(c)


def test_base_url_for_nebius_resolves_from_the_table():
    assert drone_room.base_url_for("nebius", {}) == NEBIUS_URL
    assert drone_room.base_url_for("nebius", None) == NEBIUS_URL


def test_entry_base_url_overrides_the_table():
    url = drone_room.base_url_for("nebius", {"base_url": "https://proxy.example/v1"})
    assert url == "https://proxy.example/v1"


# ── a new provider in the Stone needs no body release ──────────────────────
def _acme_row(slot, dotenv_path=None):
    if slot == "acme":
        return {"slot": "acme", "label": "Acme", "dialect": "openai",
                "base_url": "https://api.acme.example/v1", "key_prefix": ()}
    return provider_table.row(slot, dotenv_path)


def test_new_openai_provider_in_table_is_drone_eligible(monkeypatch):
    monkeypatch.setattr(ds, "_table_row", _acme_row, raising=False)
    monkeypatch.setattr(provider_table, "row", _acme_row)
    ring = {"acme": {"key": "ak"}}
    c = {x["source"]: x for x in ds.drone_candidates(ring, aedk_present=False)}
    assert "acme" in c, "a tabled openai-dialect provider must be a candidate"
    assert c["acme"]["dialect"] == "openai"
    assert c["acme"]["base_url"] == "https://api.acme.example/v1"


def test_new_provider_base_url_resolves_without_code_change(monkeypatch):
    monkeypatch.setattr(provider_table, "row", _acme_row)
    assert drone_room.base_url_for("acme", {}) == "https://api.acme.example/v1"


# ── the natives keep their OpenAI-compatible doors ─────────────────────────
def test_native_three_keep_their_compat_urls():
    assert drone_room.base_url_for("openai", {}) == "https://api.openai.com/v1"
    assert drone_room.base_url_for("anthropic", {}) == "https://api.anthropic.com/v1"
    assert drone_room.base_url_for("gemini", {}).endswith("/openai"), \
        "the drone speaks OpenAI dialect to Gemini via the /openai compat door"


def test_mistral_and_berget_still_resolve():
    assert drone_room.base_url_for("mistral", {}) == "https://api.mistral.ai/v1"
    assert drone_room.base_url_for("berget", {}) == "https://api.berget.ai/v1"


# ── a missing base URL is a configuration fault, not the network ───────────
def test_unconfigured_provider_raises_a_named_error():
    with pytest.raises(ds.ProviderNotConfigured):
        drone_room.base_url_for("ghost", {}) or ds.require_base_url("ghost", "")


def test_onboard_names_misconfiguration_instead_of_blaming_the_network():
    def misconfigured():
        raise ds.ProviderNotConfigured("ghost")

    sandbox = {"available": True, "kind": "bwrap"}
    out = ds.onboard({"available": True, "source": "ghost"}, "m",
                     key_present=True, list_models=misconfigured,
                     probe_tool_call=lambda m: True, sandbox=sandbox)
    assert out["ok"] is False
    remedy = out["remedy"].lower()
    assert "network" not in remedy
    assert "configur" in remedy or "base url" in remedy
