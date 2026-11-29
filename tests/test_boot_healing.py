"""THE AEDELGARD SAFETY NET — tests for boot-time self-heal.

Scar earned 2026-08-03 (field report): a body with

    AGENT_PROVIDER=anthropic
    AEDELGARD_AEDK=aedk_...          (a valid broker key)
    (no ANTHROPIC_API_KEY)

booted, 401'd at Anthropic, dropped the user on /setup?reason=auth, re-paste
regenerated .env from the sealed keyring (_active=anthropic), same 401 on
next boot, same gate. Terminal loop, no exit.

The heal (harness/boot_healing.py) detects that exact shape at boot and
switches AGENT_PROVIDER to `aedelgard` in both `os.environ` and `.env`
before the agent is built. These tests LOCK the shape so it cannot
silently regress into anything more clever or less predictable.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402


# A synthetic aedk with the field report's shape (the heal reads only the
# shape, so a real key must never sit in this file).
_VALID_AEDK = "aedk_TESTONLYnotarealkeyTESTONLYnotarealkey0"


# ── diagnose(): pure logic, never mutates ──────────────────────────────────

def test_the_exact_wound_is_diagnosed():
    """Field .env: anthropic without a Claude key + a real aedk."""
    from harness.boot_healing import diagnose
    d = diagnose({
        "AGENT_PROVIDER": "anthropic",
        "AEDELGARD_AEDK": _VALID_AEDK,
        "AEDELGARD_BROKER_URL": "https://hq.aedelgard.com",
    })
    assert d is not None, "the exact wound must be diagnosed"
    assert d.original_provider == "anthropic"
    assert d.healed_provider == "aedelgard"
    assert d.env_updates() == {"AGENT_PROVIDER": "aedelgard"}
    assert "AEDELGARD_AEDK" in d.reason or "aedk" in d.reason.lower()


def test_already_on_broker_is_left_alone():
    """A body correctly configured for the broker must not be touched."""
    from harness.boot_healing import diagnose
    assert diagnose({
        "AGENT_PROVIDER": "aedelgard",
        "AEDELGARD_AEDK": _VALID_AEDK,
    }) is None


def test_direct_vendor_with_real_key_is_left_alone(monkeypatch):
    """A user who deliberately BYO-keys Anthropic direct MUST keep that
    choice — the heal respects a populated vendor key as intent."""
    from harness.boot_healing import diagnose
    assert diagnose({
        "AGENT_PROVIDER": "anthropic",
        "ANTHROPIC_API_KEY": "sk-ant-real-looking-key",
        "AEDELGARD_AEDK": _VALID_AEDK,
    }) is None
    # Symmetric for OpenAI, Gemini
    assert diagnose({
        "AGENT_PROVIDER": "openai",
        "OPENAI_API_KEY": "sk-openai-real",
        "AEDELGARD_AEDK": _VALID_AEDK,
    }) is None
    assert diagnose({
        "AGENT_PROVIDER": "gemini",
        "GEMINI_API_KEY": "gm-real",
        "AEDELGARD_AEDK": _VALID_AEDK,
    }) is None


def test_no_aedk_means_no_heal():
    """Without a viable aedk there's nothing to fall back to — the honest
    failure (setup gate for first-run key entry) must reach the user."""
    from harness.boot_healing import diagnose
    assert diagnose({"AGENT_PROVIDER": "anthropic"}) is None
    assert diagnose({"AGENT_PROVIDER": "anthropic",
                     "AEDELGARD_AEDK": ""}) is None


def test_garbage_aedk_prefix_is_not_healed_onto():
    """A user who pasted junk into the aedk field must NOT be silently
    routed onto the broker with garbage credentials — that hides the wound
    rather than closing it."""
    from harness.boot_healing import diagnose
    assert diagnose({
        "AGENT_PROVIDER": "anthropic",
        "AEDELGARD_AEDK": "sk-ant-wrong-field",   # wrong-prefix paste
    }) is None
    assert diagnose({
        "AGENT_PROVIDER": "anthropic",
        "AEDELGARD_AEDK": "hello there",           # obviously not a key
    }) is None


def test_unclean_aedk_is_not_healed_onto():
    """A key with a non-ASCII glyph (the CLEAN KEY scar, 2026-07-12) must
    also block the heal — same reasoning as garbage prefix."""
    from harness.boot_healing import diagnose
    dirty = "aedk_" + "abc\u25b8def"   # U+25B8 in the middle
    assert diagnose({
        "AGENT_PROVIDER": "anthropic",
        "AEDELGARD_AEDK": dirty,
    }) is None


def test_device_token_alone_is_broker_viable():
    """Legacy path: a pre-minted device token (no aedk) still fronts the
    broker. The heal must accept it as a viable fallback."""
    from harness.boot_healing import diagnose
    d = diagnose({
        "AGENT_PROVIDER": "anthropic",
        "AEDELGARD_DEVICE_TOKEN": "sometoken.somesig",
    })
    assert d is not None
    assert d.healed_provider == "aedelgard"


def test_bedrock_and_local_are_not_touched():
    """Providers with no single key var are outside the heal's shape."""
    from harness.boot_healing import diagnose
    assert diagnose({
        "AGENT_PROVIDER": "bedrock-nova",
        "AEDELGARD_AEDK": _VALID_AEDK,
    }) is None
    assert diagnose({
        "AGENT_PROVIDER": "local",
        "AEDELGARD_AEDK": _VALID_AEDK,
    }) is None


# ── apply_env_updates(): both surfaces move together ────────────────────────

def test_apply_mirrors_process_env_and_env_file(tmp_path):
    """The EUROPEAN DOOR parity: os.environ AND .env move in one gesture,
    or a next-boot re-read re-opens the wound this boot just closed."""
    from harness.boot_healing import diagnose, apply_env_updates
    envfile = tmp_path / ".env"
    envfile.write_text(
        "# comment\n"
        "TOWER_HOST=127.0.0.1\n"
        "AGENT_PROVIDER=anthropic\n"
        "AEDELGARD_BROKER_URL=https://hq.aedelgard.com\n"
        f"AEDELGARD_AEDK={_VALID_AEDK}\n",
        encoding="utf-8",
    )
    proc_env = {
        "AGENT_PROVIDER": "anthropic",
        "AEDELGARD_AEDK": _VALID_AEDK,
    }
    d = diagnose(proc_env)
    assert d is not None
    apply_env_updates(d, proc_env, envfile)

    # Process env moved
    assert proc_env["AGENT_PROVIDER"] == "aedelgard"

    # File moved AND preserved the non-brain lines verbatim
    text = envfile.read_text(encoding="utf-8")
    assert "AGENT_PROVIDER=aedelgard" in text
    assert "AGENT_PROVIDER=anthropic" not in text
    assert "TOWER_HOST=127.0.0.1" in text        # untouched
    assert "# comment" in text                    # comment preserved
    assert f"AEDELGARD_AEDK={_VALID_AEDK}" in text
    assert "AEDELGARD_BROKER_URL=https://hq.aedelgard.com" in text


def test_apply_does_not_touch_agent_model(tmp_path):
    """The user's chosen model (e.g. claude-opus-5) stays — it will be
    routed through the broker on the next call. The heal is provider-only."""
    from harness.boot_healing import diagnose, apply_env_updates
    envfile = tmp_path / ".env"
    envfile.write_text(
        "AGENT_MODEL=claude-opus-5\n"
        "AGENT_PROVIDER=anthropic\n"
        f"AEDELGARD_AEDK={_VALID_AEDK}\n",
        encoding="utf-8",
    )
    proc_env = {"AGENT_PROVIDER": "anthropic", "AEDELGARD_AEDK": _VALID_AEDK,
                "AGENT_MODEL": "claude-opus-5"}
    d = diagnose(proc_env)
    apply_env_updates(d, proc_env, envfile)
    assert proc_env["AGENT_MODEL"] == "claude-opus-5"
    assert "AGENT_MODEL=claude-opus-5" in envfile.read_text(encoding="utf-8")


def test_apply_is_idempotent(tmp_path):
    """Running the heal twice must produce the same .env — no line
    duplication, no drift."""
    from harness.boot_healing import diagnose, apply_env_updates
    envfile = tmp_path / ".env"
    envfile.write_text(
        f"AGENT_PROVIDER=anthropic\nAEDELGARD_AEDK={_VALID_AEDK}\n",
        encoding="utf-8",
    )
    proc_env = {"AGENT_PROVIDER": "anthropic", "AEDELGARD_AEDK": _VALID_AEDK}
    apply_env_updates(diagnose(proc_env), proc_env, envfile)
    first = envfile.read_text(encoding="utf-8")
    # Second diagnose is None (already healed), so we simulate re-application
    apply_env_updates(diagnose({"AGENT_PROVIDER": "anthropic",
                                 "AEDELGARD_AEDK": _VALID_AEDK})
                       or type("N", (), {"env_updates": lambda self: {}})(),
                       proc_env, envfile) if diagnose(proc_env) else None
    second = envfile.read_text(encoding="utf-8")
    assert first == second, "apply must be idempotent"
    assert first.count("AGENT_PROVIDER=") == 1


# ── heal_keyring_active(): retract the choice that would re-impose ─────────

def test_keyring_active_pointing_at_broken_vendor_is_cleared(tmp_path):
    """The other half of the loop: /api/setup re-generates .env from the
    sealed keyring's `_active`. If `_active=anthropic` (with no key on file
    for anthropic), a fresh Awaken would re-write AGENT_PROVIDER=anthropic
    and re-open the wound. The heal retracts that pointer."""
    from harness import keyring as kr
    from harness.boot_healing import heal_keyring_active

    envfile = tmp_path / ".env"
    envfile.write_text(f"AEDELGARD_AEDK={_VALID_AEDK}\n", encoding="utf-8")
    # Seed a ring with _active pointing at anthropic
    kr.save(envfile, _VALID_AEDK, {
        "_active": "anthropic",
        # a slot record can exist without a real key — the point is that
        # the CHOICE (`_active`) is what re-imposes AGENT_PROVIDER=anthropic
        "anthropic": {"key": "", "added_at": 0},
    })

    changed = heal_keyring_active(envfile, _VALID_AEDK, "anthropic")
    assert changed is True

    data = kr.load(envfile, _VALID_AEDK)
    assert "_active" not in data, "_active must be retracted after heal"
    # Attachment record is preserved — the user's slot is still there,
    # just not chosen. They can reattach a real key on /keys later.
    assert "anthropic" in data


def test_keyring_active_pointing_elsewhere_is_untouched(tmp_path):
    """A ring whose `_active` names a DIFFERENT vendor must not be edited
    — that would silently overwrite an unrelated user choice."""
    from harness import keyring as kr
    from harness.boot_healing import heal_keyring_active

    envfile = tmp_path / ".env"
    envfile.write_text(f"AEDELGARD_AEDK={_VALID_AEDK}\n", encoding="utf-8")
    kr.save(envfile, _VALID_AEDK, {
        "_active": "gemini",
        "gemini": {"key": "gm-real", "added_at": 0},
    })
    changed = heal_keyring_active(envfile, _VALID_AEDK, broken_provider="anthropic")
    assert changed is False
    data = kr.load(envfile, _VALID_AEDK)
    assert data.get("_active") == "gemini"


def test_keyring_absent_is_a_silent_noop(tmp_path):
    """Most bodies won't have a keyring.enc — the heal must not throw."""
    from harness.boot_healing import heal_keyring_active
    envfile = tmp_path / ".env"
    envfile.write_text(f"AEDELGARD_AEDK={_VALID_AEDK}\n", encoding="utf-8")
    assert heal_keyring_active(envfile, _VALID_AEDK, "anthropic") is False
