"""THE AEDELGARD SAFETY NET (v0.25.3) — boot-time self-heal for the
terminal_auth loop.

Wound (2026-08-03): a body configured with

    AGENT_PROVIDER=anthropic   (direct-vendor)
    AEDELGARD_AEDK=aedk_…       (a perfectly valid broker key sitting RIGHT
                                 THERE, unused)
    (no ANTHROPIC_API_KEY)

would boot, fail its first turn with 401 at Anthropic, land the user on
`/setup?reason=auth`, accept a re-paste of the aedk, regenerate `.env` from
the sealed keyring which still had `_active=anthropic`, and slam the same
door in the user's face on the next boot. Loop, no exit, no diagnostic.

The doctrine printed on the front door of the capability manifest —
    "The Aedelgard key is the door. Model changes are free under your key."
— was true. The boot didn't listen to it.

The heal (this module):
  1. At boot, detect the shape: AGENT_PROVIDER points at a direct vendor,
     that vendor's key is absent, but AEDELGARD_AEDK is present and
     structurally valid.
  2. Switch AGENT_PROVIDER to `aedelgard` in-process AND in `.env` (both
     surfaces move together — THE EUROPEAN DOOR parity).
  3. Clear the sealed keyring's `_active` pointer if it names the same
     broken vendor. Provider attachments themselves are preserved; only
     the CHOICE that would re-impose the wound is retracted.
  4. Log a clear, honest one-liner naming the diagnosis and the heal.

The heal is DECLINE-BY-DEFAULT: it only fires when all three signals line
up. A user who deliberately wants a direct-vendor brain AND has that
vendor's key set will never see it; a user in the loop above will never
see it either — because the heal will have happened at boot and their
first turn will just work.

Pure logic — no side effects in this module until the caller opts in.
Tests: tests/test_boot_healing.py.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# Direct-vendor providers whose absent key is a healing signal. Bedrock and
# local have no single key var; aedelgard is the heal target, not a wound.
_DIRECT_VENDORS = frozenset({
    "anthropic", "openai", "gemini", "google", "melious",
    "mistral", "berget", "xai", "deepseek", "groq", "cohere", "custom",
})


@dataclass(frozen=True)
class HealDecision:
    """A boot-time diagnosis. `apply()` is the caller's job — this object
    only describes WHAT to do, so tests can inspect the decision directly."""
    original_provider: str          # what AGENT_PROVIDER was ("anthropic")
    healed_provider: str = "aedelgard"
    reason: str = ""                # human-readable diagnosis for the log
    clear_keyring_active: bool = True

    def env_updates(self) -> dict:
        """The env changes to mirror into both os.environ and .env."""
        return {"AGENT_PROVIDER": self.healed_provider}


def diagnose(env: dict) -> HealDecision | None:
    """Return a HealDecision if the boot state exhibits the wound; None if
    the boot is either fine or too ambiguous to touch. Never mutates."""
    provider = (env.get("AGENT_PROVIDER") or "").strip().lower()
    if provider in ("", "aedelgard"):
        return None  # already on the broker or unset (default anthropic path
                     # will be checked separately by main.py's requirements)
    if provider not in _DIRECT_VENDORS:
        return None  # bedrock, local, or an unknown label — not our shape

    # Read the vendor's key requirements. If ANY listed env var is populated,
    # the user genuinely wants that direct brain — do not touch.
    from .providers import provider_requirements
    needed, _hint = provider_requirements(provider)
    if not needed:
        return None
    if any((env.get(v) or "").strip() for v in needed):
        return None  # direct key present — user's intent, respect it

    # No direct key. Do we have a viable aedk to fall back to?
    aedk = (env.get("AEDELGARD_AEDK") or "").strip()
    if not aedk:
        # Also accept a pre-minted device token as broker-viable (legacy path).
        if not (env.get("AEDELGARD_DEVICE_TOKEN") or "").strip():
            return None
    else:
        # Prefix + cleanliness check: refuse to heal onto a garbage aedk.
        if not (aedk.startswith("aedk_") or aedk.startswith("grk_")):
            return None
        from .keyring import secret_defect
        if secret_defect(aedk):
            return None

    reason = (
        f"AGENT_PROVIDER={provider!r} but no {' or '.join(needed)} on file — "
        f"and a valid AEDELGARD_AEDK is present. Healing to broker mode: your "
        f"one key fronts every vendor server-side."
    )
    return HealDecision(original_provider=provider, reason=reason)


def apply_env_updates(decision: HealDecision, os_environ, dotenv_path: str | Path) -> None:
    """Mirror the heal into the running process AND the .env file. Both
    surfaces must move together (THE EUROPEAN DOOR parity) or the next boot
    will re-open the wound this boot just closed."""
    updates = decision.env_updates()
    for k, v in updates.items():
        os_environ[k] = v
    _upsert_env_file(dotenv_path, updates)


def _upsert_env_file(dotenv_path: str | Path, updates: dict) -> None:
    """Idempotent line-preserving .env upsert. Same discipline as
    tower.app._env_upsert but importable from a boot-time module without
    dragging Flask into the load path."""
    p = Path(dotenv_path)
    from .keyring import write_private
    if not p.exists():
        # Nothing to preserve; write only what we know.
        write_private(p, "\n".join(f"{k}={v}" for k, v in updates.items()) + "\n")
        return
    lines = p.read_text(encoding="utf-8").splitlines()
    remaining = dict(updates)
    out = []
    for line in lines:
        name = line.split("=", 1)[0].strip() if "=" in line else ""
        if name in remaining:
            out.append(f"{name}={remaining.pop(name)}")
        else:
            out.append(line)
    for k, v in remaining.items():
        out.append(f"{k}={v}")
    write_private(p, "\n".join(out) + "\n")


def heal_keyring_active(dotenv_path: str | Path, aedk: str, broken_provider: str) -> bool:
    """Best-effort: if the sealed keyring's `_active` names the same broken
    vendor, retract the choice. Attachments themselves are preserved — the
    user's stored keys remain reattachable via /keys. Returns True if the
    keyring was modified; False if there was nothing to heal (or the file
    is unreadable / absent, which is fine — the .env heal alone is enough
    to break the current-boot loop)."""
    if not aedk:
        return False
    try:
        from . import keyring as kr
    except Exception:
        return False
    try:
        data = kr.load(dotenv_path, aedk)
    except Exception:
        return False  # unreadable ring: leave it, .env heal is the safety net
    if data.get("_active") != broken_provider:
        return False
    data = kr.set_active(data, None)  # None = clear the choice, back to relay
    try:
        kr.save(dotenv_path, aedk, data)
    except Exception:
        return False
    return True
