"""Steward prompt & persona boundary tests.

The Steward is a silent, non-interactive housekeeping office. Its brief must:
1. Scope 'seals and vaults' explicitly to notarized Mission documents
   (notarized/), not secret/keyring storage.
2. Explicitly forbid reading, stat'ing, or inspecting keyring/secret/token
   files (e.g. local-keyring.enc, .local-keyring-secret, .env, *_token).
3. State plainly that the Steward runs strictly non-interactively (green-tier
   only): any elevated/red/DEFCON action is automatically refused without
   paging the operator, so it must file a palace note and move on.
"""
from __future__ import annotations


def test_steward_prompt_scopes_seals_to_notarized_and_forbids_secret_files():
    from harness.steward_dreamer import steward_prompt

    prompt = steward_prompt()
    low = prompt.lower()

    assert "notarized" in low, "Step 1 must scope seals/vaults to notarized/ Mission documents"
    assert "local-keyring.enc" in prompt, "Must explicitly forbid touching local-keyring.enc"
    assert ".local-keyring-secret" in prompt, "Must explicitly forbid touching .local-keyring-secret"
    assert ".env" in prompt, "Must explicitly forbid touching .env"
    assert "non-interactive" in low or "never page" in low or "green-tier" in low, (
        "Must state that the Steward is strictly non-interactive / green-tier"
    )


def test_steward_persona_states_non_interactive_green_tier_boundary():
    from harness.steward_dreamer import STEWARD_PERSONA

    low = STEWARD_PERSONA.lower()
    assert "non-interactive" in low or "green-tier" in low or "never page" in low, (
        "STEWARD_PERSONA must state the non-interactive / no-approval-card boundary"
    )
    assert "secret" in low or "keyring" in low, (
        "STEWARD_PERSONA must forbid touching keyring/secret files"
    )
