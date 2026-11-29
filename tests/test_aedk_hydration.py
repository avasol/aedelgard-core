"""The aedk is a keyring fact, never a plaintext file fact.

Sealed 2026-11-07. The wound: `AEDELGARD_AEDK` lived ONLY in plaintext .env,
because `keyring.hydrate_process_env` exported the ring's `aedelgard` slot as
the generic capability name `AEDELGARD_KEY_AEDELGARD`, while every consumer
(broker relay, mind sync, boot safety net, channel migration, pending restore,
Tower) reads `AEDELGARD_AEDK`. Delete the .env line and the broker fallback
goes dark with no error.

These tests pin the law: the ring is the source of truth for the aedk.
"""
import pytest

from harness import keyring as kr
from harness import local_keyring as lk

AEDK = "aedk_synthetic_only_not_a_real_key"


def test_hydrate_exports_the_aedk_var_consumers_read():
    """The ring's aedelgard slot must land as AEDELGARD_AEDK."""
    ring = {"aedelgard": {"key": AEDK, "added_at": 1}}
    env = {}
    kr.hydrate_process_env(ring, env)
    assert env["AEDELGARD_AEDK"] == AEDK


def test_hydrate_never_overrides_a_preexisting_aedk():
    """An explicit env value wins — hydration fills gaps, never clobbers."""
    ring = {"aedelgard": {"key": AEDK}}
    env = {"AEDELGARD_AEDK": "aedk_already_set"}
    kr.hydrate_process_env(ring, env)
    assert env["AEDELGARD_AEDK"] == "aedk_already_set"


def test_hydrate_without_an_aedelgard_slot_sets_nothing():
    """No slot on the ring means no aedk var — the honest absence."""
    env = {}
    kr.hydrate_process_env({"openai": {"key": "sk-x"}}, env)
    assert "AEDELGARD_AEDK" not in env


def test_brain_key_vars_names_the_consumers_var():
    """The mapping exists (it always did); hydration must honour it."""
    assert kr.BRAIN_KEY_VARS["aedelgard"] == "AEDELGARD_AEDK"
