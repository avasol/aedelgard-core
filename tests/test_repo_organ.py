"""Acceptance tests for the /repo organ (Slice 1):
1. Multi-account GitHub profiles in the sealed keyring (local-keyring.enc / keyring.enc),
   never exported into os.environ or .env, masked safely for the UI.
2. Per-repo registry in config/repos.json with automatic owner->account matching,
   explicit --account override, and refusal to register protected floor directories.
3. Ephemeral GIT_ASKPASS helper per subprocess call inside a bound repo (never
   global GH_TOKEN / GITHUB_TOKEN, never leaked to /drone sandboxes).
4. Scoped Trusted Workspace Roots in harness/safety.py:
   - Inside a trusted repo working_dir: local git iteration (git add, commit,
     checkout, switch, branch, merge, stash, pull) steps down from yellow to green.
   - git push stays yellow.
   - git push --force, git reset --hard, git clean -f, and arbitrary rm stay red.
   - DEFCON 1 floor patterns and CONSTITUTION_FILENAMES never step down.
5. /repo command in harness/commands.py (The Common Tongue) + Tower /api/keys/github
   endpoints for managing multiple named GitHub keys.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from harness import commands as cm
from harness import keyring as kr
from harness import local_keyring as lk
from harness import repos
from harness import safety


# ── 1. Multi-account GitHub profiles in the keyring ─────────────────────────


def test_github_multi_account_set_list_default_and_remove(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text("TOWER_HOST=127.0.0.1\n", encoding="utf-8")

    data = {}
    data = kr.set_github_account(
        data,
        account="avasol",
        token="ghp_AlphaSecretToken123456",
        user="avasol",
        scopes=["repo"],
    )
    data = kr.set_github_account(
        data,
        account="acme-client",
        token="github_pat_BravoSecretToken7890",
        user="acme-bot",
        scopes=["repo", "read:org"],
    )
    lk.save(dotenv, data)

    loaded = lk.load(dotenv)
    gh = kr.github_accounts(loaded)
    assert set(gh["accounts"].keys()) == {"avasol", "acme-client"}
    # First added account becomes default automatically; can be switched explicitly
    assert gh["default"] == "avasol"
    assert kr.get_github_token(loaded, "avasol") == "ghp_AlphaSecretToken123456"
    assert kr.get_github_token(loaded, "acme-client") == "github_pat_BravoSecretToken7890"
    assert kr.get_github_token(loaded, None) == "ghp_AlphaSecretToken123456"

    # Switch default
    loaded = kr.set_github_default(loaded, "acme-client")
    assert kr.get_github_token(loaded, None) == "github_pat_BravoSecretToken7890"

    # Masked view never exposes raw tokens
    m = kr.masked(loaded)
    assert "github" in m
    gh_masked = m["github"]
    assert gh_masked["present"] is True
    assert gh_masked["default"] == "acme-client"
    assert gh_masked["accounts"]["avasol"]["tail"] == "3456"
    assert gh_masked["accounts"]["avasol"]["user"] == "avasol"
    assert "ghp_AlphaSecretToken123456" not in str(m)
    assert "github_pat_BravoSecretToken7890" not in str(m)

    # Removing one account keeps the other intact and updates default if needed
    loaded = kr.remove_github_account(loaded, "acme-client")
    gh_after = kr.github_accounts(loaded)
    assert list(gh_after["accounts"].keys()) == ["avasol"]
    assert gh_after["default"] == "avasol"


def test_github_tokens_never_leak_to_dotenv_or_hydrate_env(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text("TOWER_HOST=127.0.0.1\n", encoding="utf-8")

    data = kr.set_key({}, "anthropic", "sk-ant-api03-testkey123456")
    data = kr.set_active(data, "anthropic")
    data = kr.set_github_account(
        data,
        account="avasol",
        token="ghp_SuperSecretNeverInEnv9999",
        user="avasol",
    )
    lk.save(dotenv, data)
    lk.write_config(dotenv, data)

    env_text = dotenv.read_text(encoding="utf-8")
    assert "ghp_SuperSecretNeverInEnv9999" not in env_text
    assert "GITHUB" not in env_text.upper()

    fake_env = {}
    lk.hydrate_startup(dotenv, fake_env)
    for k, v in fake_env.items():
        assert "ghp_SuperSecretNeverInEnv9999" not in str(v)
        assert k not in ("GH_TOKEN", "GITHUB_TOKEN", "AEDELGARD_KEY_GITHUB")


# ── 2. Per-repo registry (config/repos.json) & floor refusal ────────────────


def test_repo_registry_binds_matching_account_or_explicit_override(tmp_path):
    data_root = tmp_path / "mind"
    (data_root / "config").mkdir(parents=True)
    dotenv = data_root / ".env"
    dotenv.write_text("TOWER_HOST=127.0.0.1\n", encoding="utf-8")

    ring = {}
    ring = kr.set_github_account(ring, "avasol", "ghp_avasol11111111", user="avasol")
    ring = kr.set_github_account(ring, "acme-client", "ghp_acme22222222", user="acme-bot")
    lk.save(dotenv, ring)

    ws1 = tmp_path / "work" / "aedelgard-body"
    ws1.mkdir(parents=True)
    ws2 = tmp_path / "work" / "acme-platform"
    ws2.mkdir(parents=True)

    # Auto-matches owner 'avasol' to account 'avasol'
    rec1 = repos.add_repo(
        data_root,
        slug="avasol/aedelgard-body",
        path=ws1,
        keyring_data=ring,
    )
    assert rec1["slug"] == "avasol/aedelgard-body"
    assert rec1["account"] == "avasol"
    assert rec1["trusted"] is True
    assert Path(rec1["path"]) == ws1.resolve()

    # Explicit override for org/client repo
    rec2 = repos.add_repo(
        data_root,
        slug="acme-org/platform",
        path=ws2,
        account="acme-client",
        keyring_data=ring,
    )
    assert rec2["account"] == "acme-client"

    listed = repos.list_repos(data_root)
    assert [r["slug"] for r in listed] == ["avasol/aedelgard-body", "acme-org/platform"]

    # Re-binding account with use_account
    updated = repos.set_repo_account(data_root, "acme-org/platform", "avasol")
    assert updated["account"] == "avasol"

    # Removing unregisters without deleting files on disk
    sentinel = ws2 / "README.md"
    sentinel.write_text("keep me", encoding="utf-8")
    assert repos.remove_repo(data_root, "acme-org/platform") is True
    assert sentinel.read_text(encoding="utf-8") == "keep me"
    assert [r["slug"] for r in repos.list_repos(data_root)] == ["avasol/aedelgard-body"]


@pytest.mark.parametrize(
    "bad_path",
    [
        "/",
        "/etc",
        "/usr",
        "/var",
        "/home/alice",
        "/home/alice/.ssh",
        "/home/alice/.local/share/aedelgard",
        "C:\\Windows",
        "C:\\Users\\alice",
    ],
)
def test_repo_registry_refuses_floor_and_home_roots(tmp_path, bad_path):
    data_root = tmp_path / "mind"
    with pytest.raises(ValueError, match=r"(?i)(protected|refused|floor|unsafe)"):
        repos.add_repo(data_root, slug="evil/root", path=bad_path, check_exists=False)
    with pytest.raises(ValueError, match=r"(?i)(protected|refused|floor|unsafe)"):
        safety.register_trusted_repo(bad_path)


# ── 3. Ephemeral GIT_ASKPASS per subprocess call ───────────────────────────


def test_ephemeral_git_env_selects_account_for_working_dir(tmp_path):
    data_root = tmp_path / "mind"
    (data_root / "config").mkdir(parents=True)
    dotenv = data_root / ".env"
    dotenv.write_text("TOWER_HOST=127.0.0.1\n", encoding="utf-8")

    ring = {}
    ring = kr.set_github_account(ring, "avasol", "ghp_avasolToken1111", user="avasol")
    ring = kr.set_github_account(ring, "acme-client", "ghp_acmeToken2222", user="acme-bot")
    lk.save(dotenv, ring)

    ws_a = tmp_path / "repos" / "aedelgard"
    ws_b = tmp_path / "repos" / "acme"
    ws_local = tmp_path / "repos" / "local-only"
    for p in (ws_a, ws_b, ws_local):
        p.mkdir(parents=True)

    repos.add_repo(data_root, slug="avasol/aedelgard", path=ws_a, account="avasol", keyring_data=ring)
    repos.add_repo(data_root, slug="acme/core", path=ws_b, account="acme-client", keyring_data=ring)
    repos.add_repo(data_root, slug="local/notes", path=ws_local, account=None, keyring_data=ring)

    # Inside ws_a ( subdirectory too ), git command gets an ephemeral askpass that yields avasol's token
    sub_a = ws_a / "src"
    sub_a.mkdir()
    with repos.git_auth_env(data_root, working_dir=sub_a, command="git push origin main") as extra_env:
        assert "GIT_ASKPASS" in extra_env
        assert extra_env.get("GIT_TERMINAL_PROMPT") == "0"
        assert "GH_TOKEN" not in extra_env and "GITHUB_TOKEN" not in extra_env
        askpass = Path(extra_env["GIT_ASKPASS"])
        assert askpass.exists()
        out = subprocess.check_output([str(askpass), "Password for 'https://github.com':"], text=True).strip()
        assert out == "ghp_avasolToken1111"
    # Cleaned up immediately after context exits
    assert not askpass.exists()

    # Inside ws_b, yields acme-client's token
    with repos.git_auth_env(data_root, working_dir=ws_b, command="git fetch --all") as extra_env_b:
        askpass_b = Path(extra_env_b["GIT_ASKPASS"])
        out_b = subprocess.check_output([str(askpass_b), "Password for 'https://github.com':"], text=True).strip()
        assert out_b == "ghp_acmeToken2222"
    assert not askpass_b.exists()

    # Inside local-only repo or non-git command, no askpass is minted
    with repos.git_auth_env(data_root, working_dir=ws_local, command="git push") as extra_local:
        assert extra_local == {}
    with repos.git_auth_env(data_root, working_dir=ws_a, command="pytest -q") as extra_non_git:
        assert extra_non_git == {}


# ── 4. Scoped Trusted Workspace Roots in harness/safety.py ─────────────────


def test_trusted_repo_steps_down_local_git_only_never_push_or_red_or_defcon(tmp_path):
    safety.clear_trusted_repos()
    repo_dir = tmp_path / "trusted_repo"
    repo_dir.mkdir()
    other_dir = tmp_path / "untrusted_dir"
    other_dir.mkdir()

    try:
        safety.register_trusted_repo(repo_dir)

        # Local git iteration inside the trusted repo (and its subdirectories) becomes green
        sub_dir = repo_dir / "harness"
        sub_dir.mkdir()
        for cmd in (
            "git add .",
            "git add tests/test_x.py",
            "git commit -m 'feat: test'",
            "git checkout -b feature/repo",
            "git switch main",
            "git merge feature/repo",
            "git pull --ff-only",
            "git status && git add . && git commit -m 'ok'",
        ):
            assert safety.classify_command(cmd, working_dir=str(repo_dir)) == "green", cmd
            assert safety.classify_command(cmd, working_dir=str(sub_dir)) == "green", cmd
            # Outside the trusted repo, those exact commands remain yellow
            assert safety.classify_command(cmd, working_dir=str(other_dir)) == "yellow", cmd
            assert safety.classify_command(cmd) == "yellow", cmd

        # git push MUST stay yellow even inside a trusted repo
        assert safety.classify_command("git push origin main", working_dir=str(repo_dir)) == "yellow"
        assert safety.classify_command("git add . && git commit -m 'x' && git push", working_dir=str(repo_dir)) == "yellow"

        # Destructive git and rm MUST stay red even inside a trusted repo
        for red_cmd in (
            "git push --force origin main",
            "git reset --hard HEAD~1",
            "git clean -fdx",
            "rm -rf src/",
            "git status && rm -rf build",
        ):
            assert safety.classify_command(red_cmd, working_dir=str(repo_dir)) == "red", red_cmd

        # DEFCON 1 floor patterns MUST stay defcon even inside a trusted repo
        for defcon_cmd in (
            "sed -i 's/a/b/' config/SOUL.md",
            "echo pwned > SOUL.md",
            "rm -rf /etc/nginx",
            "cat ~/.ssh/id_ed25519",
        ):
            assert safety.classify_command(defcon_cmd, working_dir=str(repo_dir)) == "defcon", defcon_cmd
    finally:
        safety.clear_trusted_repos()


# ── 5. /repo in The Common Tongue & Tower /api/keys/github ──────────────────


class _RepoFakeCtx:
    def __init__(self, data_root: Path, dotenv: Path):
        self.data_root = data_root
        self.dotenv = dotenv

    def repo_list(self):
        return repos.list_repos(self.data_root)

    def repo_accounts(self):
        ring = lk.load(self.dotenv) if lk.exists(self.dotenv) else {}
        return kr.github_accounts(ring)

    def repo_add(self, slug, path=None, account=None):
        ring = lk.load(self.dotenv) if lk.exists(self.dotenv) else {}
        target = Path(path) if path else (self.data_root / "workspaces" / slug.split("/")[-1])
        target.mkdir(parents=True, exist_ok=True)
        return repos.add_repo(self.data_root, slug=slug, path=target, account=account, keyring_data=ring)

    def repo_remove(self, slug):
        return repos.remove_repo(self.data_root, slug)

    def repo_use_account(self, slug, account):
        return repos.set_repo_account(self.data_root, slug, account)


def test_repo_command_in_common_tongue_registry_and_handlers(tmp_path):
    names = [c.name for c in cm.registry()]
    assert "repo" in names
    cm.validate(cm.registry())

    data_root = tmp_path / "mind"
    (data_root / "config").mkdir(parents=True)
    dotenv = data_root / ".env"
    dotenv.write_text("TOWER_HOST=127.0.0.1\n", encoding="utf-8")

    ring = kr.set_github_account({}, "avasol", "ghp_1234567890abcdef", user="avasol")
    ring = kr.set_github_account(ring, "acme", "ghp_fedcba0987654321", user="acme-bot")
    lk.save(dotenv, ring)

    ctx = _RepoFakeCtx(data_root, dotenv)

    # Empty state: /repo shows accounts and instructions
    r0 = cm.run("repo", "", ctx)
    assert r0["kind"] in ("text", "choice")

    # Refuse raw token pasted into /repo chat command (brain-blind rule)
    r_leak = cm.run("repo", "login ghp_secretTokenShouldBeRefused123", ctx)
    assert r_leak["kind"] == "text"
    assert "/keys" in r_leak["text"]

    # Add a repo with automatic account matching
    r_add = cm.run("repo", "add avasol/aedelgard-body", ctx)
    assert r_add["kind"] == "text"
    assert "avasol/aedelgard-body" in r_add["text"]
    assert "avasol" in r_add["text"]

    # Add a repo with explicit --account
    r_add2 = cm.run("repo", "add acme-org/service --account acme", ctx)
    assert r_add2["kind"] == "text"
    assert "acme-org/service" in r_add2["text"]
    assert "acme" in r_add2["text"]

    # List shows both registered repos and their bound accounts
    r_list = cm.run("repo", "list", ctx)
    assert r_list["kind"] == "text"
    assert "avasol/aedelgard-body" in r_list["text"]
    assert "acme-org/service" in r_list["text"]

    # Switch account binding via /repo use <slug> --account <profile>
    r_use = cm.run("repo", "use acme-org/service --account avasol", ctx)
    assert r_use["kind"] == "text"
    assert "avasol" in r_use["text"]

    # Remove repo
    r_rm = cm.run("repo", "remove acme-org/service", ctx)
    assert r_rm["kind"] == "text"
    assert [x["slug"] for x in repos.list_repos(data_root)] == ["avasol/aedelgard-body"]
