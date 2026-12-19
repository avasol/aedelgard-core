"""THE KEYCHAIN — every secret this body holds, masked until asked for.

harness/keychain.py reads the sealed ring and the repo registry; it can check a
GitHub token by asking GitHub alone (no model, no prompt). tower/keychain_routes.py
serves it:

    GET    /api/keychain                          masked state, never a secret
    POST   /api/keychain/reveal                   {"kind", "id"} -> one secret,
                                                  from this machine only, never cached
    POST   /api/keychain/github/<account>/test    the token, its scopes and expiry,
                                                  and each bound repo's access
    POST   /api/keychain/repos/<slug>/account     {"account"} rebinds a repo
    DELETE /api/keychain/repos/<slug>             unregisters it (files stay)

Deleting a key and replacing a token stay on the existing /api/keys routes.
"""
from __future__ import annotations

import json

import httpx
import pytest

from harness import keyring as kr
from harness import local_keyring as lk
from _tower_login import log_in

OPENAI = "sk-synthetic-openai-0001"
TAVILY = "tvly-synthetic-0002"
PAT = "ghp_synthetic000000000000000000000003"
PAT2 = "github_pat_synthetic0000000000000004"


@pytest.fixture
def body(tmp_path, monkeypatch):
    from tower.app import create_tower
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AGENT_PROVIDER", "openai")
    (tmp_path / "consent.json").write_text(json.dumps({"accepted": True}))
    ring = {"openai": {"key": OPENAI}, "tavily": {"key": TAVILY}, "_active": "openai"}
    ring = kr.set_github_account(ring, account="work", token=PAT, user="octo", scopes=["repo"])
    ring = kr.set_github_account(ring, account="side", token=PAT2, user="octo2")
    lk.save(tmp_path / ".env", ring)
    for name in ("alpha", "beta"):
        (tmp_path / "workspaces" / name).mkdir(parents=True)
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "config" / "repos.json").write_text(json.dumps({"repos": [
        {"slug": "octo/alpha", "path": str(tmp_path / "workspaces" / "alpha"), "account": "work",
         "remote_url": "https://github.com/octo/alpha.git", "trusted": True, "heading": None},
        {"slug": "octo/beta", "path": str(tmp_path / "workspaces" / "beta"), "account": "work",
         "remote_url": "https://github.com/octo/beta.git", "trusted": True, "heading": "beta-work"},
    ]}))
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client(), tmp_path


def _github(seen, user_status=200):
    """A GitHub that answers /user and two repos; records every host it is asked."""
    def handler(req):
        seen.append(req.url.host)
        assert req.headers["Authorization"] == f"Bearer {PAT}"
        if req.url.path == "/user":
            if user_status != 200:
                return httpx.Response(user_status, json={"message": "Bad credentials"})
            return httpx.Response(200, json={"login": "octo"}, headers={
                "X-OAuth-Scopes": "repo, read:org",
                "github-authentication-token-expiration": "2027-01-31 00:00:00 UTC"})
        if req.url.path == "/repos/octo/alpha":
            return httpx.Response(200, json={"permissions": {"admin": False, "push": True, "pull": True}})
        return httpx.Response(404, json={"message": "Not Found"})
    return httpx.MockTransport(handler)


# ── the masked state ─────────────────────────────────────────────────────────

def test_the_state_lists_every_secret_masked_and_never_the_secret(body):
    c, _ = body
    r = c.get("/api/keychain")
    assert r.status_code == 200
    text = r.get_data(as_text=True)
    for secret in (OPENAI, TAVILY, PAT, PAT2):
        assert secret not in text
    d = r.get_json()
    assert d["reveal_allowed"] is True
    brains = {b["slot"]: b for b in d["brains"]}
    assert brains["openai"]["tail"] == OPENAI[-4:] and brains["openai"]["active"] is True
    assert [x["slot"] for x in d["capabilities"]] == ["tavily"]
    gh = {a["name"]: a for a in d["github"]["accounts"]}
    assert d["github"]["default"] == "work"
    assert gh["work"]["tail"] == PAT[-4:] and gh["work"]["user"] == "octo"
    assert gh["work"]["kind"] == "classic" and gh["side"]["kind"] == "fine-grained"
    assert [x["slug"] for x in d["repos"]] == ["octo/alpha", "octo/beta"]
    assert d["repos"][1]["heading"] == "beta-work"


# ── reveal ───────────────────────────────────────────────────────────────────

def test_reveal_hands_back_exactly_the_one_secret_asked_for_and_is_never_cached(body):
    c, _ = body
    hdr = {"X-Aedelgard-Reveal-Token": c.application.config["REVEAL_TOKEN"]}
    for kind, ident, secret in (("slot", "openai", OPENAI), ("slot", "tavily", TAVILY),
                                ("github", "work", PAT), ("github", "side", PAT2)):
        r = c.post("/api/keychain/reveal", json={"kind": kind, "id": ident}, headers=hdr)
        assert r.status_code == 200, (kind, ident)
        assert r.get_json() == {"kind": kind, "id": ident, "value": secret}
        assert "no-store" in r.headers.get("Cache-Control", "")


def test_reveal_refuses_what_it_does_not_hold(body):
    c, _ = body
    hdr = {"X-Aedelgard-Reveal-Token": c.application.config["REVEAL_TOKEN"]}
    for payload in ({"kind": "slot", "id": "anthropic"}, {"kind": "github", "id": "nobody"},
                    {"kind": "slot", "id": "_active"}, {"kind": "wat", "id": "openai"}, {}):
        assert c.post("/api/keychain/reveal", json=payload, headers=hdr).status_code in (400, 404), payload


def test_reveal_answers_this_machine_only_and_never_a_read_or_another_site(body, monkeypatch):
    c, _ = body
    log_in(c, monkeypatch)   # past the Tower login, reveal still answers this machine only
    hdr = {"X-Aedelgard-Reveal-Token": c.application.config["REVEAL_TOKEN"]}
    ask = {"kind": "slot", "id": "openai"}
    far = c.post("/api/keychain/reveal", json=ask, headers=hdr, environ_base={"REMOTE_ADDR": "192.168.1.20"})
    assert far.status_code == 403 and OPENAI not in far.get_data(as_text=True)
    assert c.get("/api/keychain", environ_base={"REMOTE_ADDR": "192.168.1.20"}).get_json()["reveal_allowed"] is False
    assert c.get("/api/keychain/reveal").status_code == 405
    xs = c.post("/api/keychain/reveal", json=ask, headers={**hdr, "Sec-Fetch-Site": "cross-site"})
    assert xs.status_code == 403 and OPENAI not in xs.get_data(as_text=True)


# ── the GitHub check: GitHub alone, no model ─────────────────────────────────

def test_the_github_check_asks_github_alone_and_reports_scopes_expiry_and_repo_access(body, monkeypatch):
    c, root = body
    from harness import keychain
    seen = []
    monkeypatch.setattr(keychain, "TRANSPORT", _github(seen))
    r = c.post("/api/keychain/github/work/test")
    assert r.status_code == 200
    d = r.get_json()
    assert set(seen) == {"api.github.com"}                     # nothing else was asked
    assert d["status"] == "ok" and d["login"] == "octo"
    assert d["scopes"] == ["repo", "read:org"]
    assert d["expires"].startswith("2027-01-31")
    assert d["repos"] == {"octo/alpha": "push", "octo/beta": "none"}
    stored = (root / "github_checks.json").read_text(encoding="utf-8")
    assert PAT not in stored
    state = c.get("/api/keychain").get_json()
    work = next(a for a in state["github"]["accounts"] if a["name"] == "work")
    assert work["check"]["status"] == "ok" and work["check"]["expires"].startswith("2027-01-31")
    assert {x["slug"]: x["access"] for x in state["repos"]} == {"octo/alpha": "push", "octo/beta": "none"}


def test_a_rejected_token_is_failed_and_a_silent_github_is_unreachable(body, monkeypatch):
    c, _ = body
    from harness import keychain
    monkeypatch.setattr(keychain, "TRANSPORT", _github([], user_status=401))
    d = c.post("/api/keychain/github/work/test").get_json()
    assert d["status"] == "failed" and "rejected" in d["reason"]

    def down(req):
        raise httpx.ConnectError("no route")
    monkeypatch.setattr(keychain, "TRANSPORT", httpx.MockTransport(down))
    d = c.post("/api/keychain/github/work/test").get_json()
    assert d["status"] == "unreachable"
    assert c.post("/api/keychain/github/nobody/test").status_code == 404


def test_a_replaced_token_forgets_the_old_check(body, monkeypatch):
    c, root = body
    from harness import keychain
    monkeypatch.setattr(keychain, "TRANSPORT", _github([]))
    c.post("/api/keychain/github/work/test")
    ring = kr.set_github_account(lk.load(root / ".env"), account="work",
                                 token="ghp_synthetic_replacement_0000000009", user="octo")
    lk.save(root / ".env", ring)
    state = c.get("/api/keychain").get_json()
    work = next(a for a in state["github"]["accounts"] if a["name"] == "work")
    assert work["check"] is None and work["tail"] == "0009"
    assert all(x["access"] is None for x in state["repos"])


# ── repositories ─────────────────────────────────────────────────────────────

def test_a_repo_can_be_rebound_to_another_account_but_not_to_a_stranger(body):
    c, root = body
    assert c.post("/api/keychain/repos/octo/alpha/account", json={"account": "nobody"}).status_code == 404
    assert c.post("/api/keychain/repos/octo/gamma/account", json={"account": "side"}).status_code == 404
    r = c.post("/api/keychain/repos/octo/alpha/account", json={"account": "side"})
    assert r.status_code == 200
    doc = json.loads((root / "config" / "repos.json").read_text())
    assert next(x for x in doc["repos"] if x["slug"] == "octo/alpha")["account"] == "side"


def test_unregistering_a_repo_keeps_its_files(body):
    c, root = body
    (root / "workspaces" / "alpha" / "README.md").write_text("keep me")
    assert c.delete("/api/keychain/repos/octo/alpha").status_code == 200
    assert c.delete("/api/keychain/repos/octo/alpha").status_code == 404
    doc = json.loads((root / "config" / "repos.json").read_text())
    assert [x["slug"] for x in doc["repos"]] == ["octo/beta"]
    assert (root / "workspaces" / "alpha" / "README.md").read_text() == "keep me"


def test_the_shell_sends_keys_to_keys_and_repos_not_to_the_old_page():
    """Every way the chat shell points at keys opens the viewer when it is loaded;
    /keys is only the fallback when the viewer script is missing."""
    import re
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    for m in re.finditer(r"<a [^>]*href=\"/keys\"[^>]*>", html):
        assert "AeKeychain" in m.group(0), m.group(0)
    for m in re.finditer(r"window\.location(?:\.href)?\s*=\s*[^;]*'/keys[^;]*;", html):
        before = html[max(0, m.start() - 160):m.start()]
        assert "AeKeychain" in before, m.group(0)
    assert "var u=d.keys_url||'/keys';" not in html or "AeKeychain.open('model')" in html
