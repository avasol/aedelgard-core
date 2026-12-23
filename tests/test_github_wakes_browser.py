"""GITHUB WAKES in the browser: connected on Keys, ruled in Routines, seen in
the activity rail. A real Tower on a synthetic local keyring answers
/api/github/* and /api/keys*; nothing reaches GitHub.

Someone who never connects GitHub sees only an empty "When something happens"
list in Routines. Set AE_SHOTS=<folder> to keep screenshots."""
from __future__ import annotations

import json
import os

import pytest

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page
from harness import github_wake as gw
from harness import keyring as kr
from harness import local_keyring as lk

SCRIPTS = ["signal-bar.js", "signal-keys.js", "signal-rail.js", "signal-rhythms.js", "signal-shelves.js", "signal-when.js"]
INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")
PAT = "ghp_synthetic000000000000000000000003"


def _shot(page, name):
    folder = os.environ.get("AE_SHOTS")
    if folder:
        page.screenshot(path=os.path.join(folder, name + ".png"), full_page=False)


@pytest.fixture
def body(tmp_path, monkeypatch):
    from tower.app import create_tower
    for var in ("AEDELGARD_AEDK", "AEDELGARD_GITHUB_WAKE", "GITHUB_WEBHOOK_SECRET",
                "AEDELGARD_GITHUB_WAKE_CAP_USD", "GITHUB_TOKEN", "GH_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    (tmp_path / "consent.json").write_text(json.dumps({"accepted": True}))
    lk.save(tmp_path / ".env", kr.set_github_account({}, account="work", token=PAT, user="octo"))
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    gw.configure(tmp_path)
    monkeypatch.setattr(gw, "month_spend", lambda root=None: 0.42)
    yield app.test_client(), tmp_path
    gw.configure(None)


def _open(client, fn, viewport=(1360, 950)):
    api = {
        "/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}},
        "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
        "/api/scheduler": {"heartbeat_enabled": True, "heartbeat_interval": 30, "valid_intervals": [10, 30, 60]},
        "/api/practices": {"shelves": [], "log": []},
    }

    def wrapped(page):
        def forward(r):
            path = "/" + r.request.url.split("/", 3)[3]
            resp = client.open(path, method=r.request.method,
                               json=r.request.post_data_json if r.request.post_data else None)
            r.fulfill(status=resp.status_code, content_type=resp.mimetype, body=resp.get_data(as_text=True))
        for pat in ("**/api/keychain**", "**/api/keys/**", "**/api/keys", "**/api/github/**", "**/api/azure/**"):
            page.route(pat, forward)
        page.wait_for_selector("#sigLead[data-state]")
        return fn(page)
    return open_page("chat.html", "/", wrapped, api=api, viewport=viewport, init_script=INIT,
                     ctx={"body_version": "t", "shell_version": "", "signal_scripts": SCRIPTS,
                          "reveal_token": client.application.config["REVEAL_TOKEN"]})


def _routines(page):
    page.locator("#triadTabs [data-pillar='memory']").click()
    page.locator("#mayaSidebar [data-door='routines']").click()
    page.wait_for_selector("#aeWhenView")


def test_never_connected_shows_only_an_empty_list_in_routines(body):
    client, _ = body

    def fn(page):
        _routines(page)
        page.wait_for_selector("#aeWhenView button.wh-btn")
        _shot(page, "routines-not-connected")
        return page.locator("#aeWhenView").inner_text(), page.locator(".rl-row[data-key^='wk:']").count()
    (text, rows), errors, _ = _open(client, fn)
    assert errors == []
    assert "When something happens" in text and "Nothing here yet" in text
    assert rows == 0


def test_connect_on_keys_then_rule_it_in_routines(body):
    client, root = body

    def fn(page):
        page.locator("#aeGear").click()
        page.locator("#aspKeys").click()
        box = page.locator("#kcGithubWake")
        box.wait_for()
        page.wait_for_function("document.querySelector('#kcGithubWake p').textContent.length > 0")
        off = box.locator("p").first.inner_text()
        box.locator("select").first.select_option("poll")
        box.locator("input[type=number]").fill("5")
        box.locator("button.kc-save").click()
        page.wait_for_function("document.querySelector('#kcGithubWake .kc-note').textContent.indexOf('on') > -1")
        box.scroll_into_view_if_needed()
        _shot(page, "keys-github-wakes")
        on = box.locator("p").first.inner_text()
        _routines(page)
        page.wait_for_selector("#whGithub .wh-rule")
        green = page.locator(".wh-rule[data-rule='checks_green'] select")
        green.select_option("merge")
        page.wait_for_selector(".wh-rule[data-rule='checks_green'][data-then='merge']")
        _shot(page, "routines-rules")
        return off, on, page.locator("#whGithub").inner_text()
    (off, on, rules), errors, _ = _open(client, fn)
    assert errors == []
    assert off.startswith("Off.") and "Merging stays yours" in off
    assert on.startswith("On, asking GitHub every 5 minutes") and "$0.42 of $5.00" in on
    assert "When every check passes on a pull request you watch," in rules
    assert "workflow file" in rules
    saved = gw.settings(root)
    assert saved["door"] == "poll" and saved["cap_usd"] == 5.0 and saved["rules"] == {"checks_green": "merge"}
    assert gw.ready() and gw.token() == PAT          # read with the ring's account, no env needed


def test_the_webhook_door_keeps_its_secret_in_the_ring(body):
    client, root = body

    def fn(page):
        page.locator("#aeGear").click()
        page.locator("#aspKeys").click()
        box = page.locator("#kcGithubWake")
        box.wait_for()
        box.locator("select").first.select_option("webhook")
        box.locator("input[type=number]").fill("3")
        box.get_by_role("button", name="Make one").click()
        made = box.locator("input[autocomplete=off]").input_value()
        box.locator("button.kc-save").click()
        page.wait_for_function("document.querySelector('#kcGithubWake .kc-note').textContent.indexOf('on') > -1")
        return made, box.inner_text()
    (made, text), errors, _ = _open(client, fn)
    assert errors == [] and len(made) == 48
    assert lk.load(root / ".env")[gw.RING_SLOT]["key"] == made
    assert made not in (root / "github" / "settings.json").read_text()
    assert "/api/github/webhook" in text and "Releases" in text


def test_a_github_wake_is_one_rail_row_with_how_it_ended(body):
    client, _ = body
    wakes = {"wakes": [
        {"ts": "2026-12-20T17:40:00Z", "channel": "github", "outcome": "acted", "tools": ["run_shell"],
         "reason": "Renamed the flag as asked and pushed.", "what": "[SYSTEM:GITHUB] New activity on what you watch (1): octo/alpha#7 comment"},
        {"ts": "2026-12-20T17:20:00Z", "channel": "github", "outcome": "silent", "tools": [],
         "reason": "the review only says thanks", "what": "[SYSTEM:GITHUB] New activity on what you watch (1): octo/alpha#7 review (approved)"}]}

    def fn(page):
        page.clock.set_fixed_time("2026-12-20T17:45:00Z")
        page.evaluate("d => window.dispatchEvent(new CustomEvent('ae:pulse', {detail: {wakes: d}}))", wakes)
        row = page.locator(".rl-row[data-key='wk:github']")
        row.wait_for()
        row.locator(".rl-main").click()
        _shot(page, "rail-github-row")
        return row.inner_text()
    text, errors, _ = _open(client, fn)
    assert errors == []
    assert "GitHub · acted" in text and "Renamed the flag" in text
    assert "stayed silent · the review only says thanks" in text and "used run_shell" in text
