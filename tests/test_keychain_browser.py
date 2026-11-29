"""KEYS & REPOS in the browser (tower/static/signal-keys.js), under the gear.

A real Tower on a synthetic local keyring feeds the page; GitHub is a
MockTransport. What the page does is checked against the ring and the repo
registry afterwards."""
from __future__ import annotations

import json

import httpx
import pytest

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page
from harness import keyring as kr
from harness import local_keyring as lk

SCRIPTS = ["signal-bar.js", "signal-keys.js"]
INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;window.AE_REVEAL_MS=600;")
OPENAI = "sk-synthetic-openai-0001"
PAT = "ghp_synthetic000000000000000000000003"
NEW_PAT = "ghp_synthetic_replacement_0000000009"


@pytest.fixture
def body(tmp_path, monkeypatch):
    from harness import keychain
    from tower.app import create_tower
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AGENT_PROVIDER", "openai")
    (tmp_path / "consent.json").write_text(json.dumps({"accepted": True}))
    ring = kr.set_github_account({"openai": {"key": OPENAI}, "_active": "openai"},
                                 account="work", token=PAT, user="octo", scopes=["repo"])
    ring = kr.set_github_account(ring, account="side", token="github_pat_synthetic0000000000000004", user="octo2")
    lk.save(tmp_path / ".env", ring)
    (tmp_path / "workspaces" / "alpha").mkdir(parents=True)
    (tmp_path / "config").mkdir(exist_ok=True)
    (tmp_path / "config" / "repos.json").write_text(json.dumps({"repos": [
        {"slug": "octo/alpha", "path": str(tmp_path / "workspaces" / "alpha"), "account": "work",
         "remote_url": "https://github.com/octo/alpha.git", "trusted": True, "heading": None}]}))

    def github(req):
        if req.url.path == "/user":
            return httpx.Response(200, json={"login": "octo"}, headers={
                "X-OAuth-Scopes": "repo", "github-authentication-token-expiration": "2027-01-31 00:00:00 UTC"})
        return httpx.Response(200, json={"permissions": {"admin": False, "push": True, "pull": True}})
    monkeypatch.setattr(keychain, "TRANSPORT", httpx.MockTransport(github))
    monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(200, json={"login": "octo"},
                                                                    request=httpx.Request("GET", a[0])))
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client(), tmp_path


def _open(client, fn, viewport=(1360, 950)):
    api = {
        "/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}},
        "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
    }

    def wrapped(page):
        def forward(r):
            path = "/" + r.request.url.split("/", 3)[3]
            hdrs = {}
            tok = r.request.headers.get("x-aedelgard-reveal-token")
            if tok:
                hdrs["X-Aedelgard-Reveal-Token"] = tok
            resp = client.open(path, method=r.request.method, headers=hdrs,
                               json=r.request.post_data_json if r.request.post_data else None)
            r.fulfill(status=resp.status_code, content_type="application/json", body=resp.get_data(as_text=True))
        page.route("**/api/keychain**", forward)
        page.route("**/api/keys/**", forward)
        page.route("**/api/keys", forward)
        page.route("**/api/relaunch", lambda r: r.fulfill(status=200, content_type="application/json", body="{}"))
        page.wait_for_selector("#sigLead[data-state]")
        page.locator("#aeGear").click()
        page.locator("#aspKeys").click()
        page.wait_for_selector("#keychain .kc-row[data-kind='repo']")
        return fn(page)
    return open_page("chat.html", "/", wrapped, ctx={"body_version": "t", "shell_version": "", "signal_scripts": SCRIPTS, "reveal_token": client.application.config["REVEAL_TOKEN"]},
                     api=api, viewport=viewport, init_script=INIT)


def test_the_gear_opens_keys_and_repos_with_every_secret_masked(body):
    client, _ = body

    def fn(page):
        return (page.locator("#aspKeys").inner_text(), page.locator("#keychain").inner_text(),
                page.evaluate("document.getElementById('aeMenu').classList.contains('show')"),
                page.locator("#keychain .kc-copy:not([disabled])").count())
    (label, text, menu_open, copyable), errors, _ = _open(client, fn)
    assert errors == []
    assert "Keys & Repos" in label and not menu_open
    for secret in (OPENAI, PAT):
        assert secret not in text
    assert OPENAI[-4:] in text and PAT[-4:] in text
    for title in ("BRAIN KEYS", "GITHUB ACCOUNTS", "REPOSITORIES"):
        assert title.lower() in text.lower()
    assert copyable == 0                       # nothing can be copied until it is shown


def test_the_eye_shows_a_secret_for_a_moment_then_hides_it(body):
    client, _ = body

    def fn(page):
        row = page.locator("#keychain .kc-row[data-kind='slot'][data-id='openai']")
        row.locator(".kc-eye").click()
        page.wait_for_function("document.querySelector(\"#keychain .kc-row[data-id='openai'] .kc-val\").textContent.indexOf('sk-') === 0")
        shown = row.locator(".kc-val").inner_text()
        copy_on = row.locator(".kc-copy").is_enabled()
        page.wait_for_function("document.querySelector(\"#keychain .kc-row[data-id='openai'] .kc-val\").textContent.indexOf('sk-') < 0")
        return shown, copy_on, row.locator(".kc-val").inner_text(), row.locator(".kc-copy").is_enabled()
    (shown, copy_on, after, copy_after), errors, _ = _open(client, fn)
    assert errors == []
    assert shown == OPENAI and copy_on
    assert OPENAI not in after and not copy_after


def test_delete_asks_twice(body):
    client, root = body

    def fn(page):
        row = page.locator("#keychain .kc-row[data-kind='github'][data-id='side']")
        row.locator(".kc-del").click()
        first = row.locator(".kc-del").inner_text()
        held = "side" in kr.github_accounts(lk.load(root / ".env"))["accounts"]
        row.locator(".kc-del").click()
        page.wait_for_function("!document.querySelector(\"#keychain .kc-row[data-id='side']\")")
        return first, held
    (first, held_after_one_click), errors, _ = _open(client, fn)
    assert errors == []
    assert first == "Confirm delete" and held_after_one_click
    assert "side" not in kr.github_accounts(lk.load(root / ".env"))["accounts"]


def test_a_token_is_replaced_in_place_and_checked_with_github_alone(body):
    client, root = body

    def fn(page):
        row = page.locator("#keychain .kc-row[data-kind='github'][data-id='work']")
        row.locator(".kc-replace").click()
        row.locator(".kc-form input").fill(NEW_PAT)
        row.locator(".kc-save").click()
        page.wait_for_function("document.querySelector(\"#keychain .kc-row[data-id='work'] .kc-val\").textContent.indexOf('0009') >= 0")
        page.locator("#keychain .kc-row[data-kind='github'][data-id='work'] .kc-test").click()
        page.wait_for_function("document.querySelector(\"#keychain .kc-row[data-kind='repo']\").textContent.indexOf('can push') >= 0")
        return page.locator("#keychain").inner_text()
    (text, errors, _) = _open(client, fn)
    assert errors == []
    assert kr.get_github_token(lk.load(root / ".env"), "work") == NEW_PAT
    assert NEW_PAT not in text
    assert "expires 2027-01-31" in text and "can push" in text


def test_a_repo_is_rebound_from_its_row(body):
    client, root = body

    def fn(page):
        sel = page.locator("#keychain .kc-row[data-kind='repo'] select")
        with page.expect_response(
            lambda r: r.url.endswith("/api/keychain") and r.request.method == "GET",
            timeout=15000,
        ):
            with page.expect_response(
                lambda r: "/api/keychain/repos/" in r.url and r.request.method == "POST",
                timeout=15000,
            ):
                sel.select_option("side")
        page.wait_for_function(
            "(() => {"
            " const m = document.getElementById('kcMsg');"
            " const s = document.querySelector(\"#keychain .kc-row[data-kind='repo'] select\");"
            " return !!m && m.textContent.indexOf('pushes as side') >= 0 && !!s && s.value === 'side';"
            "})()",
            timeout=15000,
        )
    (_, errors, _) = _open(client, fn)
    assert errors == []
    doc = json.loads((root / "config" / "repos.json").read_text())
    assert doc["repos"][0]["account"] == "side"


def test_keys_and_repos_fit_a_phone(body):
    client, _ = body

    def fn(page):
        return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    (fits, errors, _) = _open(client, fn, viewport=(390, 844))
    assert errors == [] and fits


ANTHROPIC = "sk-ant-synthetic-attach-0007"
DISCORD = "synthetic.discord.bot.token.0008"
THIRD_PAT = "ghp_synthetic_third_account_00000006"


def test_nothing_in_keys_and_repos_sends_you_to_the_old_keys_page(body):
    client, _ = body

    def fn(page):
        return page.locator("#keychain a[href^='/keys']").count()
    (links, errors, _) = _open(client, fn)
    assert errors == [] and links == 0


def test_a_brain_key_is_attached_in_keys_and_repos(body):
    client, root = body

    def fn(page):
        form = page.locator("#kcAttachBrain")
        form.locator("select").select_option("anthropic")
        form.locator("input[name='key']").fill(ANTHROPIC)
        form.locator("button[type='submit']").click()
        page.wait_for_selector("#keychain .kc-row[data-kind='slot'][data-id='anthropic']")
        return page.locator("#keychain").inner_text()
    (text, errors, _) = _open(client, fn)
    assert errors == []
    assert lk.load(root / ".env")["anthropic"]["key"] == ANTHROPIC
    assert ANTHROPIC not in text and ANTHROPIC[-4:] in text


def test_a_channel_key_is_attached_in_keys_and_repos(body):
    client, root = body

    def fn(page):
        form = page.locator("#kcAttachCapability")
        form.locator("select").select_option("discord")
        form.locator("input[name='key']").fill(DISCORD)
        form.locator("button[type='submit']").click()
        page.wait_for_selector("#keychain .kc-row[data-kind='slot'][data-id='discord']")
    (_, errors, _) = _open(client, fn)
    assert errors == []
    assert lk.load(root / ".env")["discord"]["key"] == DISCORD


def test_a_github_account_is_added_in_keys_and_repos_and_checked(body):
    client, root = body

    def fn(page):
        form = page.locator("#kcAddGithub")
        form.locator("input[name='account']").fill("third")
        form.locator("input[name='token']").fill(THIRD_PAT)
        form.locator("button[type='submit']").click()
        page.wait_for_function("(document.querySelector(\"#keychain .kc-row[data-kind='github'][data-id='third']\") || {textContent: ''}).textContent.indexOf('works') >= 0")
        return page.locator("#keychain").inner_text()
    (text, errors, _) = _open(client, fn)
    assert errors == []
    assert kr.get_github_token(lk.load(root / ".env"), "third") == THIRD_PAT
    assert THIRD_PAT not in text


def test_chat_can_send_you_here_with_its_reason(body):
    client, _ = body

    def fn(page):
        page.evaluate("window.AeKeychain.open('auth')")
        page.wait_for_selector("#keychain .kc-row[data-kind='repo']")
        return page.locator("#kcMsg").inner_text()
    (said, errors, _) = _open(client, fn)
    assert errors == [] and "brain key" in said.lower()


def test_image_keys_are_listed_and_reordered_in_keys_and_repos(body):
    client, root = body
    from harness import image_backends
    ring = lk.load(root / ".env")
    ring["gemini"] = {"key": "AIza-synthetic-gemini-0002"}
    ring["nebius"] = {"key": "nb-synthetic-nebius-00003"}
    lk.save(root / ".env", ring)
    (root / "aedelsten-catalogue.json").write_text(json.dumps({"models": [
        {"provider": p, "id": "img", "purpose": "image"} for p in ("openai", "google", "nebius")]}))

    def fn(page):
        rows = "#keychain .kc-row[data-kind='image']"
        before = page.locator(rows).all_inner_texts()
        page.locator(rows + "[data-id='gemini'] .kc-move", has_text="Up").click()
        page.wait_for_function("document.getElementById('kcMsg').textContent.indexOf('tried first') >= 0")
        return (before, page.locator(rows).all_inner_texts(), page.locator("#kcMsg").inner_text(),
                page.locator(rows + "[data-id='nebius'] .kc-move").count(),
                page.locator("#keychain").inner_text())
    (before, after, msg, nebius_buttons, text), errors, _ = _open(client, fn)
    assert errors == []
    assert "image generation" in text.lower()
    assert [r.split("\n")[0] for r in before] == ["OpenAI", "Google", "Nebius"]
    assert "tried first" in before[0] and "not supported yet" in before[2]
    assert [r.split("\n")[0] for r in after] == ["Google", "OpenAI", "Nebius"]
    assert "Google is now tried first for images." in msg
    assert nebius_buttons == 0
    assert image_backends.load_order(root) == ["gemini", "openai"]
