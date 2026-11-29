"""The keyring — attachments beneath the aedk (v0.10.0, key doctrine Phase 2).

The seal must hold, the secrets must never surface, the aedk must persist
through every attachment change, and the mind zip must never carry the ring.
"""

import json

import pytest

from harness.keyring import (
    MAGIC, seal_keyring, unseal_keyring, load, save, set_key, remove_key,
    masked, brain_env_lines, rewrite_env, keyring_path,
)

AEDK = "aedk_test_0123456789abcdef"
BROKER = "https://hq.example.test"


# ── The seal ──────────────────────────────────────────────────────────────

def test_seal_round_trip():
    data = {"elevenlabs": {"key": "xi-secret-123", "added_at": 1}}
    blob = seal_keyring(AEDK, data)
    assert blob.startswith(MAGIC)          # the broker channel's admission ticket
    assert b"xi-secret-123" not in blob    # nothing in the clear
    assert unseal_keyring(AEDK, blob) == data


def test_wrong_key_refused():
    blob = seal_keyring(AEDK, {"anthropic": {"key": "sk-ant-x", "added_at": 1}})
    with pytest.raises(ValueError, match="does not open"):
        unseal_keyring("aedk_someone_else", blob)


def test_keyring_magic_is_not_the_minds():
    from harness.mind_sync import MAGIC as MIND_MAGIC
    assert MAGIC != MIND_MAGIC             # channels must never blur


def test_file_round_trip(tmp_path):
    dotenv = tmp_path / ".env"
    assert load(dotenv, AEDK) == {}        # empty ring before first save
    ring = set_key({}, "anthropic", "sk-ant-abc12345")
    save(dotenv, AEDK, ring)
    assert keyring_path(dotenv).exists()
    assert load(dotenv, AEDK) == ring
    raw = keyring_path(dotenv).read_bytes()
    assert b"sk-ant-abc12345" not in raw   # sealed on disk, always


# ── The mask (what a browser may see) ─────────────────────────────────────

def test_masked_never_leaks():
    ring = set_key({}, "anthropic", "sk-ant-verysecret9876")
    m = masked(ring)
    assert m["anthropic"]["present"] is True
    assert m["anthropic"]["tail"] == "9876"
    assert "sk-ant" not in json.dumps(m)
    assert "verysecret" not in json.dumps(m)


# ── The doctrine: aedk persists, attachments carry thinking ───────────────

def test_env_lines_no_attachments_relay():
    lines = brain_env_lines({}, AEDK, BROKER)
    assert "AGENT_PROVIDER=aedelgard" in lines
    assert f"AEDELGARD_AEDK={AEDK}" in lines


def test_env_lines_anthropic_attachment_does_NOT_hijack_thinking():
    """THE BROKER IS THE ANCHOR (2026-08-03): an attached
    provider slot MUST NOT carry the thinking unless `_active` explicitly
    names it. Attachment != choice. This was the LEGACY_ORDER hijack that
    armed the terminal_auth loop; sealed dead here."""
    from harness.keyring import set_active
    ring = set_key({}, "anthropic", "sk-ant-abc")
    lines = brain_env_lines(ring, AEDK, BROKER)
    assert "AGENT_PROVIDER=aedelgard" in lines, (
        "attaching anthropic must not silently steer the boot — that was "
        "the wound. Broker anchors until the picker explicitly chooses."
    )
    assert not any(l.startswith("ANTHROPIC_API_KEY=") for l in lines), (
        "no vendor key line rides while the broker is the anchor — the "
        "aedk fronts every vendor server-side."
    )
    # Only an EXPLICIT choice moves the thinking:
    ring = set_active(ring, "anthropic")
    lines = brain_env_lines(ring, AEDK, BROKER)
    assert "AGENT_PROVIDER=anthropic" in lines
    assert "ANTHROPIC_API_KEY=sk-ant-abc" in lines
    # THE ROOT PERSISTS in every case: the aedk rides along.
    assert f"AEDELGARD_AEDK={AEDK}" in lines


def test_multiple_attachments_without_active_all_defer_to_broker():
    """Two attached vendors without `_active` — neither wins. The broker
    anchors. Precedence between vendors is a category we no longer have."""
    ring = set_key(set_key({}, "gemini", "AIzaX"), "anthropic", "sk-ant-abc")
    lines = brain_env_lines(ring, AEDK, BROKER)
    assert "AGENT_PROVIDER=aedelgard" in lines, (
        "no more anthropic-precedes-gemini: broker anchors, picker chooses."
    )


def test_env_lines_removal_falls_back_to_relay():
    ring = set_key({}, "gemini", "AIzaX")
    ring = remove_key(ring, "gemini")
    lines = brain_env_lines(ring, AEDK, BROKER)
    assert "AGENT_PROVIDER=aedelgard" in lines
    assert not any(l.startswith("GEMINI_API_KEY=") for l in lines)


def test_rewrite_env_preserves_non_brain_lines(tmp_path):
    """rewrite_env preserves non-brain lines verbatim AND honours the
    broker-anchor doctrine: the emitted AGENT_PROVIDER reflects the ring's
    explicit choice, not its attachments alone. A ring with anthropic
    attached but no _active writes AGENT_PROVIDER=aedelgard."""
    from harness.keyring import set_active
    dotenv = tmp_path / ".env"
    dotenv.write_text("TOWER_HOST=127.0.0.1\nTOWER_PORT=8123\n"
                      "AGENT_PROVIDER=aedelgard\nAEDELGARD_AEDK=aedk_old\n",
                      encoding="utf-8")
    # A ring with anthropic attached but not chosen → broker still anchors
    ring = set_key({}, "anthropic", "sk-ant-new")
    rewrite_env(dotenv, ring, AEDK, BROKER)
    txt = dotenv.read_text(encoding="utf-8")
    assert "TOWER_PORT=8123" in txt               # untouched
    assert "AGENT_PROVIDER=aedelgard" in txt      # anchor holds
    assert f"AEDELGARD_AEDK={AEDK}" in txt
    assert "aedk_old" not in txt                  # brain section fully owned

    # Now explicitly choose anthropic (the picker's job) → line moves
    ring = set_active(ring, "anthropic")
    rewrite_env(dotenv, ring, AEDK, BROKER)
    txt = dotenv.read_text(encoding="utf-8")
    assert "AGENT_PROVIDER=anthropic" in txt
    assert "TOWER_PORT=8123" in txt               # still untouched


# ── The mind travels without the ring ─────────────────────────────────────

def test_mind_zip_excludes_keyring(tmp_path):
    import io
    import zipfile
    from harness.mind_sync import build_mind_zip
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "SOUL.md").write_text("# soul", encoding="utf-8")
    save(tmp_path / ".env", AEDK, set_key({}, "elevenlabs", "xi-secret"))
    # keyring.enc lives at root (never packed by area), but guard the name too:
    (tmp_path / "config" / "keyring.enc").write_bytes(b"AEDKRNG1decoy")
    (tmp_path / "config" / "capability_manifest.cache.json").write_text("{}")
    blob = build_mind_zip(tmp_path)
    names = zipfile.ZipFile(io.BytesIO(blob)).namelist()
    assert not any("keyring" in n for n in names)
    assert not any("capability_manifest" in n for n in names)
    assert "config/SOUL.md" in names


# ── Keyring-First Architecture & Capability Organs ────────────────────────

def test_hydrate_process_env_populates_thinking_and_organs():
    from harness.keyring import set_active, hydrate_process_env
    ring = {}
    ring = set_key(ring, "anthropic", "sk-ant-claude-key")
    ring = set_key(ring, "openai", "sk-openai-image-key")
    ring = set_key(ring, "elevenlabs", "xi-voice-key")
    ring = set_key(ring, "firecrawl", "fc-crawler-key")
    ring = set_key(ring, "tavily", "tvly-search-key")
    ring = set_key(ring, "discord", "discord-bot-secret")
    ring = set_active(ring, "anthropic")

    mock_env = {}
    hydrate_process_env(ring, env_dict=mock_env)

    # Thinking brain
    assert mock_env["AGENT_PROVIDER"] == "anthropic"
    assert mock_env["ANTHROPIC_API_KEY"] == "sk-ant-claude-key"

    # Organs & senses (available even though anthropic is thinking)
    assert mock_env["OPENAI_API_KEY"] == "sk-openai-image-key"
    assert mock_env["ELEVENLABS_API_KEY"] == "xi-voice-key"
    assert mock_env["FIRECRAWL_API_KEY"] == "fc-crawler-key"
    assert mock_env["TAVILY_API_KEY"] == "tvly-search-key"

    # Comms doors
    # SPEC_channels §8.1: a channel token is exported only as a capability.
    assert "DISCORD_BOT_TOKEN" not in mock_env
    assert mock_env["AEDELGARD_KEY_DISCORD"] == "discord-bot-secret"


def test_rewrite_env_exports_organ_keys_alongside_thinking_brain(tmp_path):
    from harness.keyring import set_active, rewrite_env
    dotenv = tmp_path / ".env"
    dotenv.write_text("TOWER_HOST=127.0.0.1\nTOWER_PORT=8080\n", encoding="utf-8")

    ring = {}
    ring = set_key(ring, "anthropic", "sk-ant-12345")
    ring = set_key(ring, "openai", "sk-proj-imagegen")
    ring = set_key(ring, "elevenlabs", "xi-voice-456")
    ring = set_key(ring, "discord", "discord-token-789")
    ring = set_active(ring, "anthropic")

    rewrite_env(dotenv, ring, AEDK, BROKER)
    txt = dotenv.read_text(encoding="utf-8")

    assert "AGENT_PROVIDER=anthropic" in txt
    assert "ANTHROPIC_API_KEY=sk-ant-12345" in txt
    assert "OPENAI_API_KEY=sk-proj-imagegen" in txt
    assert "ELEVENLABS_API_KEY=xi-voice-456" in txt
    # SPEC_channels §8.1: the .env never carries a channel token.
    assert "DISCORD_BOT_TOKEN" not in txt
    assert f"AEDELGARD_AEDK={AEDK}" in txt


# ── THE HELD KEYS (2026-10-12): every provider key on the ring serves the abilities ──

def test_non_active_provider_keys_are_exported_for_abilities():
    """A Gemini key that is not the thinking brain still powers image generation
    and the council (both read os.environ). Found live on a rehearsal body: Gemini
    on the ring, Anthropic thinking, and generate_image never appeared."""
    from harness.keyring import hydrate_process_env
    data = {"_active": "anthropic",
            "anthropic": {"key": "sk-ant-aaaa"},
            "gemini": {"key": "AIza-gggg"},
            "mistral": {"key": "mist-mmmm"},
            "berget": {"key": "berg-bbbb"}}
    env = {}
    hydrate_process_env(data, env)
    assert env["AGENT_PROVIDER"] == "anthropic"
    assert env["ANTHROPIC_API_KEY"] == "sk-ant-aaaa"
    assert env["GEMINI_API_KEY"] == "AIza-gggg"
    assert env["MISTRAL_API_KEY"] == "mist-mmmm"
    assert env["BERGET_API_KEY"] == "berg-bbbb"


def test_held_keys_never_override_the_active_brain_or_custom_endpoint():
    from harness.keyring import hydrate_process_env
    data = {"_active": "custom",
            "custom": {"key": "custom-key", "base_url": "https://x.example/v1", "model": "m"},
            "openai": {"key": "sk-openai"},
            "anthropic": {"key": "sk-ant-aaaa"}}
    env = {}
    hydrate_process_env(data, env)
    assert env["OPENAI_API_KEY"] == "custom-key"      # the active custom brain wins
    assert env["ANTHROPIC_API_KEY"] == "sk-ant-aaaa"


def test_held_keys_do_not_clobber_an_existing_env_value():
    from harness.keyring import hydrate_process_env
    env = {"GEMINI_API_KEY": "from-env"}
    hydrate_process_env({"_active": "anthropic", "anthropic": {"key": "a"},
                         "gemini": {"key": "ring"}}, env)
    assert env["GEMINI_API_KEY"] == "from-env"
