"""Acceptance tests for the /repo organ (Slice 2):
1. Tower /api/keys/github endpoints & /keys UI:
   - GET /api/keys/github returns masked multi-account state (never raw tokens).
   - POST /api/keys/github validates against GitHub API (fail-closed on 401/403,
     extracts login + X-OAuth-Scopes on 200, fail-open on network error when
     account name is given), seals into local-keyring.enc, and registers the
     token in redact.py's value registry.
   - POST /api/keys/github/default switches the default GitHub account.
   - DELETE /api/keys/github/<account> removes a named account.
   - /keys HTML page includes the GitHub multi-account UI controls.
2. /repo clone & heading binding:
   - repos.clone_repo validates floor safety first, runs git clone with an
     ephemeral GIT_ASKPASS for the resolved account, cleans up the askpass
     even on clone failure, and registers the repo in config/repos.json.
   - repos.set_repo_heading / repos.repos_for_heading bind 1-to-many repo
     shoulders to a compass heading slug.
   - /repo command supports `clone`, `--heading`, and `heading <slug> <heading|--clear>`,
     and `/repo list` displays bound headings.
3. Compass Shoulders (1-to-many):
   - compass_profile._DEFAULTS includes `repos` (list) and `primary_repo` (None).
   - compass_navigator.score_conversation & auto_shift_compass incorporate
     physical repo path / slug signals from config/repos.json for known headings.
   - Cross-shoulder client separation guardrail: repos.check_shoulder_guard
     and execute_tool('write_file' / 'drone_dispatch') refuse mutations inside
     a repo bound to heading B while the active compass heading is A.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from harness import commands as cm
from harness import compass as compass_mod
from harness import compass_navigator as nav
from harness import compass_profile as cprof
from harness import keyring as kr
from harness import local_keyring as lk
from harness import redact
from harness import repos
from harness import tools as htools
from tower.app import create_tower


# ── 1. Tower /api/keys/github endpoints & /keys UI ──────────────────────────


@pytest.fixture
def tower_client(tmp_path, monkeypatch):
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AGENT_PROVIDER", "openai")
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "consent.json").write_text(json.dumps({"accepted": True}), encoding="utf-8")
    lk.save(tmp_path / ".env", {"openai": {"key": "sk-initial"}, "_active": "openai"})
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client(), tmp_path


def test_api_keys_github_lifecycle_and_redaction(tower_client):
    client, root = tower_client

    # Initially empty
    r0 = client.get("/api/keys/github")
    assert r0.status_code == 200
    assert r0.json["accounts"] == {}
    assert r0.json["default"] is None

    # 1) Attach first account: auto-detects user from GitHub API response
    fake_resp_1 = MagicMock(
        status_code=200,
        headers={"X-OAuth-Scopes": "repo, read:org"},
    )
    fake_resp_1.json.return_value = {"login": "avasol"}
    tok1 = "ghp_FirstAccountSecretToken1234567890"
    with patch("httpx.get", return_value=fake_resp_1):
        r_add1 = client.post(
            "/api/keys/github",
            json={"account": "avasol", "token": tok1},
        )
    assert r_add1.status_code == 200, r_add1.json
    assert r_add1.json["account"] == "avasol"
    assert r_add1.json["user"] == "avasol"
    assert r_add1.json["default"] == "avasol"

    # Token is registered in redact value registry immediately
    clean_text, _ = redact.redact_text(f"leaked {tok1} here")
    assert tok1 not in clean_text

    # 2) Attach second account (client account with custom profile handle)
    fake_resp_2 = MagicMock(
        status_code=200,
        headers={"X-OAuth-Scopes": "repo"},
    )
    fake_resp_2.json.return_value = {"login": "acme-bot"}
    tok2 = "github_pat_SecondClientSecretToken9876543210"
    with patch("httpx.get", return_value=fake_resp_2):
        r_add2 = client.post(
            "/api/keys/github",
            json={"account": "acme-client", "token": tok2},
        )
    assert r_add2.status_code == 200, r_add2.json
    assert r_add2.json["account"] == "acme-client"
    assert r_add2.json["user"] == "acme-bot"
    assert r_add2.json["default"] == "avasol"

    # GET /api/keys/github returns masked accounts (never raw tokens)
    r_list = client.get("/api/keys/github")
    assert r_list.status_code == 200
    body_str = r_list.get_data(as_text=True)
    assert tok1 not in body_str
    assert tok2 not in body_str
    assert set(r_list.json["accounts"].keys()) == {"avasol", "acme-client"}
    assert r_list.json["accounts"]["avasol"]["tail"] == "7890"
    assert r_list.json["accounts"]["acme-client"]["user"] == "acme-bot"

    # 3) Switch default account
    r_def = client.post("/api/keys/github/default", json={"account": "acme-client"})
    assert r_def.status_code == 200, r_def.json
    assert r_def.json["default"] == "acme-client"

    # Unknown account -> 404
    assert client.post("/api/keys/github/default", json={"account": "ghost"}).status_code == 404

    # 4) Reject invalid token on 401 from GitHub API
    fake_401 = MagicMock(status_code=401, headers={})
    with patch("httpx.get", return_value=fake_401):
        r_bad = client.post(
            "/api/keys/github",
            json={"account": "bad", "token": "ghp_InvalidTokenRejectedByGitHub000"},
        )
    assert r_bad.status_code == 400
    assert "rejected" in (r_bad.json.get("error") or "").lower()

    # 5) Delete an account
    r_del = client.delete("/api/keys/github/acme-client")
    assert r_del.status_code == 200, r_del.json
    assert r_del.json["default"] == "avasol"
    assert list(client.get("/api/keys/github").json["accounts"].keys()) == ["avasol"]
    assert client.delete("/api/keys/github/acme-client").status_code == 404


def test_keys_html_renders_github_multi_account_section(tower_client):
    client, _ = tower_client
    r = client.get("/keys")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "/api/keys/github" in html
    assert "github" in html.lower()


# ── 2. /repo clone & heading binding ────────────────────────────────────────


def test_repo_clone_uses_ephemeral_askpass_and_registers_repo(tmp_path):
    data_root = tmp_path / "mind"
    (data_root / "config").mkdir(parents=True)
    dotenv = data_root / ".env"
    dotenv.write_text("TOWER_HOST=127.0.0.1\n", encoding="utf-8")

    ring = kr.set_github_account({}, "avasol", "ghp_CloneSecretToken5555", user="avasol")
    lk.save(dotenv, ring)

    target = tmp_path / "cloned" / "aedelgard-body"
    seen_env = {}

    def _fake_run(cmd, **kwargs):
        env = kwargs.get("env") or {}
        seen_env.update(env)
        askpass = env.get("GIT_ASKPASS")
        if askpass:
            seen_env["_askpass_existed_during_run"] = Path(askpass).exists()
            seen_env["_askpass_path"] = askpass
        (target / ".git").mkdir(parents=True, exist_ok=True)
        return MagicMock(returncode=0, stdout="Cloning...", stderr="")

    with patch("subprocess.run", side_effect=_fake_run):
        rec = repos.clone_repo(
            data_root,
            slug="avasol/aedelgard-body",
            path=target,
            heading="aedelgard",
            keyring_data=ring,
        )

    assert rec["slug"] == "avasol/aedelgard-body"
    assert rec["account"] == "avasol"
    assert rec["heading"] == "aedelgard"
    assert seen_env.get("_askpass_existed_during_run") is True
    assert not Path(seen_env["_askpass_path"]).exists()
    assert "GH_TOKEN" not in seen_env and "GITHUB_TOKEN" not in seen_env

    # Refuses unsafe floor root before invoking git clone
    with pytest.raises(ValueError, match=r"(?i)(protected|refused|floor|unsafe)"):
        repos.clone_repo(data_root, slug="evil/root", path="/etc", keyring_data=ring)


def test_repo_heading_binding_and_command_subcommands(tmp_path):
    data_root = tmp_path / "mind"
    (data_root / "config").mkdir(parents=True)
    dotenv = data_root / ".env"
    dotenv.write_text("TOWER_HOST=127.0.0.1\n", encoding="utf-8")

    ring = kr.set_github_account({}, "avasol", "ghp_1234567890abcdef", user="avasol")
    lk.save(dotenv, ring)

    ws1 = tmp_path / "ws" / "body"
    ws2 = tmp_path / "ws" / "site"
    ws3 = tmp_path / "ws" / "acme"
    for p in (ws1, ws2, ws3):
        p.mkdir(parents=True)

    # 1-to-many: two repos bound to 'aedelgard', one to 'acme'
    repos.add_repo(data_root, "avasol/aedelgard-body", ws1, heading="aedelgard", keyring_data=ring)
    repos.add_repo(data_root, "avasol/aedelgard", ws2, heading="aedelgard", keyring_data=ring)
    repos.add_repo(data_root, "acme-org/platform", ws3, heading="acme", keyring_data=ring)

    aed_repos = repos.repos_for_heading(data_root, "aedelgard")
    assert [r["slug"] for r in aed_repos] == ["avasol/aedelgard-body", "avasol/aedelgard"]

    # Re-bind and clear heading
    updated = repos.set_repo_heading(data_root, "acme-org/platform", "client-acme")
    assert updated["heading"] == "client_acme"
    cleared = repos.set_repo_heading(data_root, "acme-org/platform", None)
    assert cleared["heading"] is None

    # Command handler supports heading binding and displays headings in /repo list
    class _Ctx:
        def repo_list(self):
            return repos.list_repos(data_root)

        def repo_accounts(self):
            return kr.github_accounts( ring )

        def repo_add(self, slug, path=None, account=None, heading=None):
            t = Path(path) if path else (tmp_path / "ws" / slug.split("/")[-1])
            t.mkdir(parents=True, exist_ok=True)
            return repos.add_repo(data_root, slug=slug, path=t, account=account, heading=heading, keyring_data=ring)

        def repo_clone(self, slug, path=None, account=None, heading=None):
            t = Path(path) if path else (tmp_path / "ws" / slug.split("/")[-1])
            t.mkdir(parents=True, exist_ok=True)
            (t / ".git").mkdir(exist_ok=True)
            return repos.clone_repo(data_root, slug=slug, path=t, account=account, heading=heading, keyring_data=ring)

        def repo_heading(self, slug, heading):
            return repos.set_repo_heading(data_root, slug, heading)

        def repo_remove(self, slug):
            return repos.remove_repo(data_root, slug)

        def repo_use_account(self, slug, account):
            return repos.set_repo_account(data_root, slug, account)

    ctx = _Ctx()
    r_bind = cm.run("repo", "heading acme-org/platform acme", ctx)
    assert r_bind["kind"] == "text"
    assert "acme" in r_bind["text"]

    r_list = cm.run("repo", "list", ctx)
    assert "aedelgard" in r_list["text"]
    assert "acme" in r_list["text"]

    r_clone = cm.run("repo", "clone avasol/aedelgard-service --heading aedelgard", ctx)
    assert r_clone["kind"] == "text"
    assert "avasol/aedelgard-service" in r_clone["text"]


# ── 3. Compass Shoulders — physical sight & cross-shoulder guardrail ────────


def test_compass_profile_defaults_include_repo_shoulders(tmp_path):
    prof = cprof.load(tmp_path, "aedelgard")
    assert prof["repos"] == []
    assert prof["primary_repo"] is None

    cprof.save(
        tmp_path,
        "aedelgard",
        {
            "repos": ["avasol/aedelgard-body", "avasol/aedelgard"],
            "primary_repo": "/data/repos/aedelgard-body",
        },
    )
    loaded = cprof.load(tmp_path, "aedelgard")
    assert loaded["repos"] == ["avasol/aedelgard-body", "avasol/aedelgard"]
    assert loaded["primary_repo"] == "/data/repos/aedelgard-body"


def test_compass_navigator_scores_registered_repo_shoulders(tmp_path):
    data_root = tmp_path / "mind"
    config_dir = data_root / "config"
    config_dir.mkdir(parents=True)

    ws_body = tmp_path / "checkouts" / "my-alpha-repo"
    ws_tax = tmp_path / "checkouts" / "my-beta-repo"
    ws_body.mkdir(parents=True)
    ws_tax.mkdir(parents=True)

    repos.add_repo(data_root, "org/alpha-service", ws_body, heading="project-alpha")
    repos.add_repo(data_root, "org/beta-ledger", ws_tax, heading="project-beta")

    # Conversation mentions only the physical path / repo slug, never the heading name itself
    messages = [
        {"role": "user", "content": f"Run pytest inside {ws_body}/tests"},
        {"role": "assistant", "content": f"Checked org/alpha-service at {ws_body}"},
    ]
    scores = nav.score_conversation(
        messages,
        available=["project-alpha", "project-beta"],
        config_dir=config_dir,
    )
    assert scores["project-alpha"] >= nav.MIN_WINNER_SCORE
    assert scores["project-beta"] == 0.0


def test_cross_shoulder_guardrail_blocks_mutation_across_headings(tmp_path, monkeypatch):
    data_root = tmp_path / "mind"
    (data_root / "config").mkdir(parents=True)
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(data_root))

    ws_aed = tmp_path / "work" / "aedelgard-body"
    ws_client = tmp_path / "work" / "client-repo"
    ws_unbound = tmp_path / "work" / "scratch-repo"
    for p in (ws_aed, ws_client, ws_unbound):
        p.mkdir(parents=True)

    repos.add_repo(data_root, "avasol/aedelgard-body", ws_aed, heading="aedelgard")
    repos.add_repo(data_root, "client/secret-app", ws_client, heading="client-alpha")
    repos.add_repo(data_root, "local/scratch", ws_unbound, heading=None)

    # When active heading is 'aedelgard':
    # 1) Same shoulder ('aedelgard') -> allowed (None)
    assert repos.check_shoulder_guard(data_root, ws_aed / "src" / "a.py", "aedelgard") is None
    # 2) Unbound repo -> allowed (None)
    assert repos.check_shoulder_guard(data_root, ws_unbound / "notes.txt", "aedelgard") is None
    # 3) Different shoulder ('client-alpha') -> blocked with clear message
    err = repos.check_shoulder_guard(data_root, ws_client / "app.py", "aedelgard")
    assert err is not None
    assert "client/secret-app" in err
    assert "client_alpha" in err or "client-alpha" in err
    assert "aedelgard" in err

    # 4) execute_tool('write_file') and execute_tool('drone_dispatch') enforce the guard
    monkeypatch.setattr(compass_mod, "current", lambda: {"name": "aedelgard", "slug": "aedelgard"})

    target_client_file = ws_client / "leaked.py"
    res_write = asyncio.run(
        htools.execute_tool("write_file", {"path": str(target_client_file), "content": "x = 1"})
    )
    assert "COMPASS GUARD" in res_write or "client/secret-app" in res_write
    assert not target_client_file.exists()

    res_drone = asyncio.run(
        htools.execute_tool(
            "drone_dispatch",
            {
                "path": str(ws_client),
                "task": "edit something",
                "test_cmd": ["python", "-m", "pytest"],
                "protected": ["tests/test_a.py"],
            },
        )
    )
    assert "COMPASS GUARD" in res_drone or "client/secret-app" in res_drone

    # Writing inside the matching shoulder ('aedelgard') succeeds
    target_aed_file = ws_aed / "ok.py"
    res_ok = asyncio.run(
        htools.execute_tool("write_file", {"path": str(target_aed_file), "content": "ok = True\n"})
    )
    assert target_aed_file.exists()
    assert "Written" in res_ok
