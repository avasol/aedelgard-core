"""THE BROKER IS THE ANCHOR — keyring `_active` doctrine, sealed 2026-08-03
by design.

Superseded (v0.25.3): the old THE COMPATIBLE DIALECT doctrine had the ring
default to legacy first-present-wins (anthropic > gemini > relay) when
`_active` was unset — a back-compat courtesy that let an attached-but-
never-explicitly-chosen vendor silently steer the body. That mechanism
armed the terminal_auth loop of 2026-08-03: his ring carried an
old anthropic attachment, no `_active` was ever set, `active_brain()`
picked anthropic, `.env` was written to match, boot 401'd against a Claude
key he never had, gate looped.

The new doctrine (design rule): "the Aedelgard broker MUST be the
default at all times unless you've specifically used the model picker."

So: broker default, always. Only an explicit `_active` naming an attached
provider slot may steer away from the broker. Attachments do NOT vote.

These tests lock the anchor. The old legacy-precedence tests (retired in
this file's git history) named the wound.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness.keyring import (  # noqa: E402
    active_brain,
    brain_env_lines,
    masked,
    set_active,
    set_key,
    slot_attached,
)


def _env(data):
    return brain_env_lines(data, aedk="aedk-test", broker_url="https://b")


# ── THE ANCHOR: broker is the default at all times ───────────────────────

def test_empty_ring_is_the_broker():
    """An empty ring anchors on the broker — the doctrine's zero point."""
    assert active_brain({}) is None
    assert "AGENT_PROVIDER=aedelgard" in _env({})


def test_ring_with_attachments_but_no_active_still_broker():
    """The exact wound shape: a ring with anthropic (and even more)
    attached, but NO `_active` set, must NOT hijack the boot. The user
    hasn't chosen — the broker is the anchor."""
    ring = set_key(set_key({}, "gemini", "AIzaX"), "anthropic", "sk-ant-x")
    assert active_brain(ring) is None, (
        "an attached anthropic slot must not silently claim the thinking — "
        "that was the LEGACY_ORDER hijack that armed the terminal_auth loop."
    )
    lines = _env(ring)
    assert "AGENT_PROVIDER=aedelgard" in lines
    # Vendor key lines are NOT written to .env when the ring is on the
    # broker — the aedk fronts every vendor server-side, no ANTHROPIC_API_KEY
    # is needed OR wanted here.
    assert not any(l.startswith("ANTHROPIC_API_KEY=") for l in lines)


def test_openai_attached_but_not_active_is_broker():
    """Symmetric: an openai attachment alone doesn't steer either."""
    ring = set_key({}, "openai", "sk-x")
    assert active_brain(ring) is None
    assert "AGENT_PROVIDER=aedelgard" in _env(ring)


# ── the user's explicit choice — the ONLY way off the anchor ─────────────

def test_explicit_active_steers_the_body(monkeypatch):
    """The picker (or an explicit /keys set-active) writes `_active`. THAT
    is the only legitimate way to leave the broker anchor."""
    ring = set_key(set_key({}, "anthropic", "sk-ant-x"), "openai", "sk-oai")
    ring = set_active(ring, "openai")
    assert active_brain(ring) == "openai"
    lines = _env(ring)
    assert "AGENT_PROVIDER=openai" in lines
    assert "OPENAI_API_KEY=sk-oai" in lines


def test_active_naming_detached_slot_falls_back_to_broker():
    """A chosen slot whose key was removed cannot carry the thinking; the
    body drops BACK to the broker (the anchor), never to another attached
    vendor by accident."""
    ring = set_key({}, "anthropic", "sk-ant-x")
    ring = set_active(ring, "openai")   # chosen; slot never had a key
    assert active_brain(ring) is None, (
        "the anchor catches you — never a silent sideways drift to anthropic."
    )
    assert "AGENT_PROVIDER=aedelgard" in _env(ring)


def test_explicit_relay_choice_matches_default():
    """Setting `_active='aedelgard'` explicitly is equivalent to no
    `_active` — both anchor on the broker."""
    ring = set_key({}, "anthropic", "sk-ant-x")
    ring["_active"] = "aedelgard"
    assert active_brain(ring) is None
    assert "AGENT_PROVIDER=aedelgard" in _env(ring)


def test_clear_active_returns_to_anchor():
    """Clearing the picker's choice restores the broker anchor — NOT the
    legacy-first-present vendor. This is the exact opposite of the old
    doctrine, and the whole point of the change."""
    ring = set_key({}, "anthropic", "sk-ant-x")
    ring = set_active(set_active(ring, "anthropic"), None)
    assert "_active" not in ring
    assert active_brain(ring) is None, (
        "cleared _active must return to broker anchor, not to legacy anthropic."
    )


# ── the slot-specific env emissions (unchanged from before) ──────────────

def test_local_slot_is_keyless_endpoint_plus_model():
    ring = {"local": {"base_url": "http://localhost:11434/v1",
                      "model": "llama3.1"}}
    ring = set_active(ring, "local")
    lines = _env(ring)
    assert "AGENT_PROVIDER=local" in lines
    assert "OPENAI_BASE_URL=http://localhost:11434/v1" in lines
    assert "OPENAI_MODEL=llama3.1" in lines
    assert not any(l.startswith("OPENAI_API_KEY=") for l in lines)


def test_custom_slot_emits_endpoint_and_key():
    ring = {"custom": {"key": "sk-or-x", "base_url": "https://openrouter.ai/api/v1",
                       "model": "deepseek/deepseek-chat"}}
    ring = set_active(ring, "custom")
    lines = _env(ring)
    assert "AGENT_PROVIDER=custom" in lines
    assert "OPENAI_API_KEY=sk-or-x" in lines
    assert "OPENAI_BASE_URL=https://openrouter.ai/api/v1" in lines
    assert "OPENAI_MODEL=deepseek/deepseek-chat" in lines


def test_anthropic_model_field_emits_only_when_active():
    """The vendor's model line rides on `.env` only when the vendor is the
    ACTIVE brain — on the broker, model choice is set via AGENT_MODEL
    (the picker) and forwarded server-side."""
    ring = set_key({}, "anthropic", "sk-ant-x")
    ring["anthropic"]["model"] = "claude-fable-5"
    # Not active yet → broker → no ANTHROPIC_MODEL line
    assert not any(l.startswith("ANTHROPIC_MODEL=") for l in _env(ring))
    # Now explicitly active → the line rides
    ring = set_active(ring, "anthropic")
    assert "ANTHROPIC_MODEL=claude-fable-5" in _env(ring)


def test_aedk_root_persists_across_every_attachment():
    for ring in ({}, set_key({}, "anthropic", "sk-ant-x"),
                 set_active(set_key({}, "openai", "sk-o"), "openai")):
        lines = _env(ring)
        assert "AEDELGARD_AEDK=aedk-test" in lines
        assert "AEDELGARD_BROKER_URL=https://b" in lines


# ── masked() and attachment semantics (unchanged) ────────────────────────

def test_masked_skips_meta_and_shows_keyless_presence():
    ring = {"_active": "local",
            "local": {"base_url": "http://localhost:11434/v1", "model": "m"},
            "anthropic": {"key": "sk-ant-12345678", "added_at": 1}}
    m = masked(ring)
    assert "_active" not in m
    assert m["local"]["present"] is True
    assert m["local"]["tail"] == ""
    assert m["anthropic"]["tail"] == "5678"


def test_slot_attached_semantics():
    assert slot_attached({"local": {"model": "m"}}, "local")
    assert not slot_attached({}, "local")
    assert slot_attached({"openai": {"key": "k"}}, "openai")
    assert not slot_attached({"openai": {}}, "openai")
    assert not slot_attached({"_active": "openai"}, "_active")
