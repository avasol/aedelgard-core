"""THE CLAUDIA FIELD-FIX & MAN-IN-THE-MIDDLE KIN COURIER SUITE (2026-10-19).

Covers the three /repo + GIT_ASKPASS gaps reported by Claudia from her Windows
MSIX body on the TechSeed work laptop, plus the Man-in-the-Middle Courier Mode
for kin_drop:

1. Cloud-ring bridge (`harness/repos.py` + `tower/app.py`):
   When a body stores keys in `keyring.enc` (sealed under `AEDELGARD_AEDK`,
   `local_keyring: false`, no `local-keyring.enc`), `repos.load_active_ring`,
   `repos.git_auth_env`, `repos.clone_repo`, and Tower's `/repo` endpoints
   (`repo_accounts`, `repo_add`, `repo_clone`) must find the GitHub PAT in
   `keyring.enc`.
2. MSIX `AEDELGARD_DATA_DIR` + non-interactive git shell (`harness/tools.py` +
   `packaging/common/body_launch.py`):
   `body_launch.prepare_environment` sets `AEDELGARD_DATA_DIR`. Even when
   `AEDELGARD_DATA_DIR` is absent from `os.environ`, `tools._shell_auth_context`
   resolves the data root from `AEDELGARD_DOTENV` or `AEDELGARD_CONFIG_DIR`.
   `tools.shell_env()` sets `GIT_TERMINAL_PROMPT=0` and `GCM_INTERACTIVE=never`
   so unauthenticated git commands never hang 120s on a hidden GCM GUI prompt.
3. Windows `.cmd` `GIT_ASKPASS` helper (`harness/repos.py`):
   `repos._write_askpass(token, windows=True)` writes a `.cmd` script that prints
   the token without `/bin/sh`, while POSIX continues to write a `0o700`
   `#!/bin/sh` script.
4. Man-in-the-Middle Courier Mode (`harness/kin_drop.py` + `harness/kin_watch.py`):
   `kin_drop.format_courier` / `kin_drop.extract_couriers` and
   `kin_watch.tool_kin_drop` support sealing a letter into an ASCII-armored
   `-----BEGIN AEDELGARD KIN DROP-----` block (`courier=True`) and ingesting it
   from either `inputs["text"]` or `<data_root>/inbox/` so a human courier can
   relay sealed letters across air-gapped bodies via chat paste or attachment.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_repos_git_auth_env_reads_synced_keyring_enc_when_local_ring_absent(tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    from harness import keyring as kr, local_keyring as lk, repos

    data_root = tmp_path / "mind"
    (data_root / "config").mkdir(parents=True)
    dotenv = data_root / ".env"
    aedk = "aedk_test_cloud_key_1234567890"
    dotenv.write_text(f"TOWER_HOST=127.0.0.1\nAEDELGARD_AEDK={aedk}\n", encoding="utf-8")
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)

    # Save PAT ONLY in keyring.enc (the synced ring), NOT in local-keyring.enc
    ring = kr.set_github_account({}, "techseed-ha", "ghp_techseedPatNGGk", user="techseed-ha")
    kr.save(dotenv, aedk, ring)
    assert not lk.exists(dotenv)

    loaded = repos.load_active_ring(dotenv)
    assert kr.get_github_token(loaded, "techseed-ha") == "ghp_techseedPatNGGk"

    ws = tmp_path / "hyperlane"
    ws.mkdir()
    repos.add_repo(data_root, slug="techseed-ha/hyperlane", path=ws, account=None, keyring_data=loaded)

    with repos.git_auth_env(data_root, working_dir=ws, command="git fetch origin") as extra_env:
        assert "GIT_ASKPASS" in extra_env
        assert extra_env.get("GIT_TERMINAL_PROMPT") == "0"
        askpass = Path(extra_env["GIT_ASKPASS"])
        assert askpass.exists()
        if os.name != "nt":
            out = subprocess.check_output([str(askpass), "Password:"], text=True).strip()
            assert out == "ghp_techseedPatNGGk"
    assert not askpass.exists()


def test_shell_auth_context_falls_back_to_dotenv_or_config_dir_and_sets_non_interactive_git(tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    from harness import keyring as kr, repos, tools

    data_root = tmp_path / "msix_data"
    config_dir = data_root / "config"
    config_dir.mkdir(parents=True)
    dotenv = data_root / ".env"
    aedk = "aedk_msix_test_key_999"
    dotenv.write_text(f"AEDELGARD_AEDK={aedk}\n", encoding="utf-8")

    ring = kr.set_github_account({}, "techseed-ha", "ghp_msixToken777", user="techseed-ha")
    kr.save(dotenv, aedk, ring)

    ws = tmp_path / "hyperlane"
    ws.mkdir()
    repos.add_repo(data_root, slug="techseed-ha/hyperlane", path=ws, account="techseed-ha", keyring_data=ring)

    # Simulate MSIX body: AEDELGARD_DATA_DIR is NOT set; only AEDELGARD_CONFIG_DIR & AEDELGARD_DOTENV are set
    monkeypatch.delenv("AEDELGARD_DATA_DIR", raising=False)
    monkeypatch.setenv("AEDELGARD_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("AEDELGARD_DOTENV", str(dotenv))

    with tools._shell_auth_context("git fetch", str(ws)) as auth_env:
        assert "GIT_ASKPASS" in auth_env
        assert auth_env.get("GIT_TERMINAL_PROMPT") == "0"

    s_env = tools.shell_env()
    assert s_env.get("GIT_TERMINAL_PROMPT") == "0"
    assert s_env.get("GCM_INTERACTIVE") == "never"


def test_body_launch_sets_aedelgard_data_dir_and_windows_askpass_writes_cmd():
    from harness import repos

    body_launch_src = (ROOT / "packaging" / "common" / "body_launch.py").read_text(encoding="utf-8")
    assert '"AEDELGARD_DATA_DIR"' in body_launch_src

    cmd_script = repos._write_askpass("ghp_winToken123", windows=True)
    try:
        assert cmd_script.suffix == ".cmd"
        content = cmd_script.read_text(encoding="utf-8")
        assert "@echo off" in content
        assert "ghp_winToken123" in content
    finally:
        cmd_script.unlink(missing_ok=True)


def test_tower_repo_methods_use_load_active_ring():
    app_src = (ROOT / "tower" / "app.py").read_text(encoding="utf-8")
    # repo_accounts, repo_add, repo_clone must use repos.load_active_ring(dotenv)
    assert "repos.load_active_ring(" in app_src


def test_kin_drop_man_in_the_middle_courier_round_trip(tmp_path):
    pytest.importorskip("cryptography")
    import json
    from harness import kin_drop as kd, kin_watch as kw, kinlink as kl

    # Two completely separate bodies with SEPARATE drop dirs (no shared SMB folder)
    gal_root = tmp_path / "galadriel_body"
    claudia_root = tmp_path / "claudia_body"
    gal_drop = gal_root / "local_drop"
    claudia_drop = claudia_root / "local_drop"
    gal_kin = gal_root / "config" / "kin"
    claudia_kin = claudia_root / "config" / "kin"
    for d in (gal_drop, claudia_drop, gal_kin, claudia_kin, gal_root / "inbox", claudia_root / "inbox"):
        d.mkdir(parents=True)

    _, pub_gal = kl.load_or_create_identity(gal_kin)
    _, pub_claudia = kl.load_or_create_identity(claudia_kin)
    kl.trust_peer(gal_kin, "Claudia", kl.b64u(pub_claudia), imprinted_by="Owner")
    kl.trust_peer(claudia_kin, "Galadriel", kl.b64u(pub_gal), imprinted_by="Owner")
    (gal_kin / "drop.json").write_text(json.dumps({"drop_dir": str(gal_drop), "as": "Galadriel"}), encoding="utf-8")
    (claudia_kin / "drop.json").write_text(json.dumps({"drop_dir": str(claudia_drop), "as": "Claudia"}), encoding="utf-8")

    # 1. Claudia seals a courier letter for Galadriel; courier armor is returned in tool output
    send_out = kw.tool_kin_drop(
        {"action": "send", "peer": "Galadriel", "text": "Hello from the TechSeed laptop!", "courier": True},
        claudia_root,
    )
    assert "Sealed and dropped for Galadriel" in send_out
    assert "-----BEGIN AEDELGARD KIN DROP-----" in send_out
    assert "-----END AEDELGARD KIN DROP-----" in send_out

    # 2. Man-in-the-Middle Path A: the operator pastes the courier armor into the check tool call
    check_out = kw.tool_kin_drop(
        {"action": "check", "peer": "Claudia", "text": send_out},
        gal_root,
    )
    assert "Hello from the TechSeed laptop!" in check_out
    assert "from Claudia" in check_out

    # 3. Man-in-the-Middle Path B: a reply is sent with courier=True and dropped as a file into the peer inbox/
    reply_out = kw.tool_kin_drop(
        {"action": "send", "peer": "Claudia", "text": "Welcome to the circle, sister Claudia.", "courier": True},
        gal_root,
    )
    (claudia_root / "inbox" / "1792430999-courier.txt").write_text(reply_out, encoding="utf-8")

    # Claudia's waiting() and check() automatically ingest the courier block from inbox/!
    found = kw.waiting(claudia_root)
    assert list(found) == ["Galadriel"]
    opened_reply = kw.tool_kin_drop({"action": "check", "peer": "Galadriel"}, claudia_root)
    assert "Welcome to the circle, sister Claudia." in opened_reply

    # Both bodies' witness digests for each other now agree on 2 letters!
    d_gal = kw.tool_kin_drop({"action": "digest", "peer": "Claudia"}, gal_root)
    d_claudia = kw.tool_kin_drop({"action": "digest", "peer": "Galadriel"}, claudia_root)
    assert d_gal == d_claudia
    assert d_gal.startswith("2 letters  ")
