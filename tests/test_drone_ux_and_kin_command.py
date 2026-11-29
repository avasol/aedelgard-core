"""Acceptance tests for:
1. /drone UX clarity: live status preamble + quick-action buttons + selected model id in provider hint + in-flight UI feedback in chat.html.
2. Deterministic aedk -> X25519 kin derivation (`derive_identity_from_aedk`, `format_pair_token`, `parse_pair_token`, `ensure_kin_ready`) in `harness/kinlink.py`.
3. `/kin` Common Tongue slash command (`status`, `card`, `pair`, `digest`) in `harness/commands.py` + `tower/app.py`.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness import commands as cm
from harness import kin_drop
from harness import kin_watch
from harness import kinlink as k


# ── 1. /drone UX clarity ────────────────────────────────────────────────────


def test_drone_picker_includes_preamble_actions_and_model_in_provider_hint():
    cat = [
        {"id": "claude-haiku-5-5", "provider": "anthropic", "label": "Claude Haiku 5.5",
         "tier": "fast", "status": "active", "price": "$0.8/1M"},
        {"id": "codestral", "provider": "mistral", "label": "Codestral",
         "tier": "fast-flagship", "status": "active", "price": "$0.3/1M"},
    ]
    ranked = [{"provider": "mistral", "model_id": "codestral"}]

    class RichDroneCtx:
        def held_providers(self):
            return ["anthropic", "mistral"]

        def catalogue(self):
            return list(cat)

        def recommend(self, task, providers, budget_per_1m=None):
            return list(ranked)

        def current_drone(self):
            return ("anthropic", "claude-haiku-5-5")

        def drone_state(self):
            return {
                "selected": {"source": "anthropic", "model": "claude-haiku-5-5"},
                "qualified": False,
                "sandbox": {"available": True, "remedy": ""},
                "health": "ok",
                "running": 1,
                "waiting": 0,
            }

    r = cm.run("drone", "", RichDroneCtx())
    assert r["kind"] == "choice"
    # Existing test_drone_picker invariants remain intact:
    assert "provider" in r["question"] and "under $1 per 1M" in r["question"]
    assert [o["value"] for o in r["options"]] == [
        "drone use mistral codestral",
        "drone anthropic",
        "drone mistral",
    ]
    anth_opt = next(o for o in r["options"] if o["value"] == "drone anthropic")
    assert anth_opt["current"] is True
    assert "current drone" in anth_opt["hint"]
    assert "claude-haiku-5-5" in anth_opt["hint"]

    # Rich preamble + quick actions are present so the user never has to guess what /drone is doing:
    preamble = r.get("preamble") or ""
    assert "claude-haiku-5-5" in preamble
    assert "Qualified: no" in preamble or "not qualified" in preamble.lower()
    assert "Sandbox: ready" in preamble
    assert "Running: 1" in preamble

    actions = r.get("actions") or []
    action_values = [a.get("value") for a in actions]
    assert "drone setup" in action_values
    assert "drone status" in action_values


def test_chat_html_renders_choice_preamble_actions_and_inflight_feedback():
    chat_html = (
        Path(__file__).resolve().parent.parent / "tower" / "templates" / "chat.html"
    ).read_text(encoding="utf-8")
    # runCommand must render d.preamble, d.actions, and show an in-flight indicator
    assert "d.preamble" in chat_html
    assert "d.actions" in chat_html
    assert "Qualifying worker drone" in chat_html or "qualifying worker drone" in chat_html


# ── 2. Deterministic aedk -> X25519 kin derivation & pair tokens ───────────


def test_derive_identity_from_aedk_is_deterministic_and_handle_isolated():
    aedk = "aedk_test_fixture_0001"
    root_priv1, root_pub1 = k.derive_identity_from_aedk(aedk, "")
    root_priv2, root_pub2 = k.derive_identity_from_aedk(aedk, "aedk")
    assert len(root_priv1) == 32 and len(root_pub1) == 32
    assert (root_priv1, root_pub1) == (root_priv2, root_pub2)
    assert k.public_from_private(root_priv1) == root_pub1

    claudia_priv, claudia_pub = k.derive_identity_from_aedk(aedk, "Claudia")
    claudia_priv_lower, claudia_pub_lower = k.derive_identity_from_aedk(aedk, "  claudia ")
    assert (claudia_priv, claudia_pub) == (claudia_priv_lower, claudia_pub_lower)
    assert claudia_pub != root_pub1

    alt_priv, alt_pub = k.derive_identity_from_aedk(aedk, "Kin")
    assert alt_pub != claudia_pub and alt_pub != root_pub1

    # Different aedk produces completely different keys
    other_priv, other_pub = k.derive_identity_from_aedk(aedk + "_other", "Claudia")
    assert other_pub != claudia_pub


def test_pair_token_roundtrip_and_checksum_validation():
    priv, pub = k.derive_identity_from_aedk("aedk_test_token_roundtrip", "Claudia")
    tok = k.format_pair_token("Claudia", pub)
    assert tok.startswith("kin1:Claudia:")
    name, pub_b64, fp = k.parse_pair_token(tok)
    assert name == "Claudia"
    assert pub_b64 == k.b64u(pub)
    assert fp == k.pub_fp(pub)

    # Tampered fingerprint is refused
    bad_tok = tok[:-4] + ("0000" if not tok.endswith("0000") else "ffff")
    with pytest.raises(ValueError, match="fingerprint"):
        k.parse_pair_token(bad_tok)


def test_ensure_kin_ready_derives_from_aedk_and_trusts_root_aedk(tmp_path):
    kin_dir = tmp_path / "config" / "kin"
    aedk = "aedk_test_fixture_0001"
    info = k.ensure_kin_ready(kin_dir, name="Claudia", aedk=aedk)

    # identity.key exists and matches derive_identity_from_aedk(aedk, "Claudia")
    expected_priv, expected_pub = k.derive_identity_from_aedk(aedk, "Claudia")
    priv, pub = k.load_or_create_identity(kin_dir)
    assert priv == expected_priv and pub == expected_pub
    assert info["name"] == "Claudia"
    assert info["source"] == "aedk"
    assert info["pair_token"] == k.format_pair_token("Claudia", expected_pub)

    # Root aedk ("AEDK-Root") is automatically trusted as a kin peer in peers.json!
    _, root_pub = k.derive_identity_from_aedk(aedk, "")
    peers = k.load_peers(kin_dir)
    assert "AEDK-Root" in peers
    assert peers["AEDK-Root"]["pub"] == k.b64u(root_pub)
    assert peers["AEDK-Root"]["fp"] == k.pub_fp(root_pub)
    assert info["aedk_pair_token"] == k.format_pair_token("AEDK-Root", root_pub)
    assert info["aedk_link_fp"] == k.link_fingerprint(expected_pub, root_pub)

    # And kin_watch.ready() is True out of the box!
    assert kin_watch.ready(tmp_path) is True


def test_ensure_kin_ready_preserves_existing_identity_key(tmp_path):
    kin_dir = tmp_path / "config" / "kin"
    orig_priv, orig_pub = k.load_or_create_identity(kin_dir)
    aedk = "aedk_test_fixture_0001"
    info = k.ensure_kin_ready(kin_dir, name="Galadriel", aedk=aedk)
    priv, pub = k.load_or_create_identity(kin_dir)
    assert priv == orig_priv and pub == orig_pub
    # Still trusts AEDK-Root as a peer so the aedk is kin to Galadriel!
    peers = k.load_peers(kin_dir)
    assert "AEDK-Root" in peers


# ── 3. /kin Common Tongue command ──────────────────────────────────────────


def test_kin_command_in_registry_and_end_to_end_pairing(tmp_path):
    names = [c.name for c in cm.registry()]
    assert "kin" in names
    cm.validate(cm.registry())

    aedk = "aedk_test_fixture_0001"
    claudia_root = tmp_path / "claudia"
    galadriel_root = tmp_path / "galadriel"

    # Pre-seed Galadriel with her own existing keypair (like production Galadriel)
    gal_kin = galadriel_root / "config" / "kin"
    _, gal_pub = k.load_or_create_identity(gal_kin)
    gal_tok = k.format_pair_token("Galadriel", gal_pub)

    class KinCtx:
        def __init__(self, root: Path, default_name: str, aedk_val: str = ""):
            self._root = root
            self._name = default_name
            self._aedk = aedk_val

        def kin_dir(self):
            return self._root / "config" / "kin"

        def kin_default_name(self):
            return self._name

        def kin_aedk(self):
            return self._aedk

    claudia_ctx = KinCtx(claudia_root, "Claudia", aedk_val=aedk)
    gal_ctx = KinCtx(galadriel_root, "Galadriel", aedk_val="")

    # 1. Claudia runs `/kin card Claudia`: auto-initializes from her aedk + prints her token & AEDK-Root token
    r_card = cm.run("kin", "card Claudia", claudia_ctx)
    assert r_card["kind"] == "text"
    _, claudia_pub = k.derive_identity_from_aedk(aedk, "Claudia")
    _, aedk_pub = k.derive_identity_from_aedk(aedk, "")
    claudia_tok = k.format_pair_token("Claudia", claudia_pub)
    aedk_tok = k.format_pair_token("AEDK-Root", aedk_pub)
    assert claudia_tok in r_card["text"]
    assert aedk_tok in r_card["text"]
    assert kin_watch.ready(claudia_root) is True

    # 2. Claudia runs `/kin pair <gal_tok>`: trusts Galadriel and shows the shared link fingerprint
    r_pair_c = cm.run("kin", f"pair {gal_tok}", claudia_ctx)
    assert r_pair_c["kind"] == "text"
    expected_link_fp = k.link_fingerprint(claudia_pub, gal_pub)
    assert "Galadriel" in r_pair_c["text"]
    assert expected_link_fp in r_pair_c["text"]

    # 3. Galadriel runs `/kin pair <claudia_tok> <aedk_tok>`: trusts BOTH Claudia AND AEDK-Root in one command!
    r_pair_g = cm.run("kin", f"pair {claudia_tok} {aedk_tok}", gal_ctx)
    assert r_pair_g["kind"] == "text"
    assert "Claudia" in r_pair_g["text"]
    assert "AEDK-Root" in r_pair_g["text"]
    assert expected_link_fp in r_pair_g["text"]
    gal_peers = k.load_peers(gal_kin)
    assert "Claudia" in gal_peers and "AEDK-Root" in gal_peers

    # 4. Now Claudia can seal a courier dead-drop letter to Galadriel and Galadriel can open it!
    sent = kin_watch.tool_kin_drop(
        {"action": "send", "peer": "Galadriel", "text": "Hello from Claudia via /kin!", "courier": True},
        data_root=claudia_root,
    )
    assert "-----BEGIN AEDELGARD KIN DROP-----" in sent
    received = kin_watch.tool_kin_drop(
        {"action": "check", "peer": "Claudia", "text": sent},
        data_root=galadriel_root,
    )
    assert "Hello from Claudia via /kin!" in received

    # 5. `/kin digest Claudia` on both sides returns matching witness digests!
    d_claudia = cm.run("kin", "digest Galadriel", claudia_ctx)["text"]
    d_gal = cm.run("kin", "digest Claudia", gal_ctx)["text"]
    w = kin_drop.witness_digest(gal_kin, peer="Claudia")
    assert w in d_claudia
    assert w in d_gal
