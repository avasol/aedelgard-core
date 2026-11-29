"""The Aedelgard key panel: its own place under the cog, split from Keys & Repos.

Contract: SPEC_key_regeneration.md section 10 (P1-P8). The service is the
stand-in in tests/_key_broker.py. Every key in this file is made up.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest  # noqa: E402

from _fidelity import DRONE, LEVEL, MODEL, history  # noqa: E402
from _key_broker import FakeBroker  # noqa: E402
from harness import keyring as kr  # noqa: E402
from harness import local_keyring as lk  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
OLD = "aedk_made_up_old_" + "o" * 24
TENANT = "t_made_up"
DEAD_BROKER = "http://127.0.0.1:9"
PANEL_JS = ROOT / "tower" / "static" / "signal-aedelgard-key.js"
INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;window.AE_REVEAL_MS=600;")


@pytest.fixture()
def broker():
    b = FakeBroker().start()
    b.add_tenant(TENANT, OLD)
    yield b
    b.stop()


def _env(monkeypatch, tmp_path, dotenv):
    for name in ("AEDELGARD_AEDK", "AEDELGARD_BROKER_URL", "AEDELGARD_VAULT_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(dotenv))
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path / "device"))


def _tower():
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


@pytest.fixture()
def keyed(tmp_path, monkeypatch, broker):
    """A Body with a key: .env names it, the ring is sealed under it."""
    root = tmp_path / "body"
    root.mkdir()
    dotenv = root / ".env"
    dotenv.write_text("AGENT_PROVIDER=anthropic\n"
                      f"AEDELGARD_BROKER_URL={broker.url}\nAEDELGARD_AEDK={OLD}\n", encoding="utf-8")
    kr.save(dotenv, OLD, kr.set_key({}, "anthropic", "sk-ant-made-up-attached"))
    _env(monkeypatch, tmp_path, dotenv)
    (root / "config").mkdir()
    (root / "config" / "mind_id").write_text("mind-made-up-1\n", encoding="utf-8")
    (root / "memory").mkdir()
    (root / "memory" / "MEMORY.md").write_text("# a made-up memory\n", encoding="utf-8")
    return _tower(), dotenv


@pytest.fixture()
def keyless(tmp_path, monkeypatch, broker):
    """A Body on its own model key, no Aedelgard key."""
    root = tmp_path / "body"
    root.mkdir()
    dotenv = root / ".env"
    ring = {"openai": {"key": "made-up-provider-key"}, "_active": "openai"}
    lk.save(dotenv, ring)
    lk.write_config(dotenv, ring)
    _env(monkeypatch, tmp_path, dotenv)
    monkeypatch.setenv("AEDELGARD_BROKER_URL", broker.url)
    return _tower(), dotenv


# ── P1-P5: the overview read ──────────────────────────────────────────────

def test_overview_with_a_key(keyed, broker):
    c, dotenv = keyed
    r = c.get("/api/aedk/overview")
    assert r.status_code == 200
    j = r.get_json()
    assert j["present"] is True and j["tail"] == OLD[-4:]
    assert j["accepted"] is True and j["checked_at"] > 0
    assert j["tier"] == "founding"
    assert j["includes"] == ["mind_sync", "keyring", "passage", "a_future_feature"]
    assert j["generation"] == 1
    assert j["backup"] == {"exists": False, "uploaded_at": None, "size": None, "stale": False}
    assert j["rotation"]["state"] == "idle"
    assert j["reveal_allowed"] is True
    assert OLD not in r.get_data(as_text=True)


def test_overview_without_a_key_asks_the_service_nothing(keyless, broker):
    c, _ = keyless
    j = c.get("/api/aedk/overview").get_json()
    assert j["present"] is False and j["includes"] == []
    assert j["accepted"] is None and j["tail"] == ""
    assert broker.log == []


def test_overview_reports_a_key_regenerated_elsewhere(keyed, broker):
    c, dotenv = keyed
    broker.rotate_elsewhere(OLD)
    j = c.get("/api/aedk/overview").get_json()
    assert j["present"] is True and j["accepted"] is False
    assert j["rotation"]["key_refused"] is True
    assert json.loads((dotenv.parent / "key_rotation.json").read_text())["key_refused"] is True


def test_overview_when_the_service_cannot_be_asked(keyed, broker, monkeypatch):
    c, _ = keyed
    monkeypatch.setenv("AEDELGARD_BROKER_URL", DEAD_BROKER)
    r = c.get("/api/aedk/overview")
    assert r.status_code == 200
    j = r.get_json()
    assert j["present"] is True and j["accepted"] is None
    assert j["backup"]["exists"] is None
    assert j["rotation"]["key_refused"] is False       # silence is not a refusal


def test_overview_is_kept_for_a_minute_and_fresh_asks_again(keyed, broker):
    c, _ = keyed
    c.get("/api/aedk/overview")
    c.get("/api/aedk/overview")
    assert broker.paths("POST").count("/v1/key/verify") == 1
    assert broker.paths("POST").count("/v1/sessions") == 1
    c.get("/api/aedk/overview?fresh=1")
    assert broker.paths("POST").count("/v1/key/verify") == 2


def test_overview_shows_a_stale_backup(keyed, broker):
    c, _ = keyed
    broker.store_mind(TENANT, b"AEDMIND2" + b"\x00" * 64, mind_id="mind-made-up-1")
    broker.tenants[TENANT]["generation"] = 2            # as after a rotation, before re-upload
    j = c.get("/api/aedk/overview").get_json()
    assert j["backup"]["exists"] is True and j["backup"]["stale"] is True
    assert j["backup"]["size"] == 72 and j["generation"] == 2


# ── P6: a page of its own ─────────────────────────────────────────────────

def test_the_key_has_a_page_of_its_own(keyed):
    c, _ = keyed
    r = c.get("/key")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "/static/signal-aedelgard-key.js" in html
    assert "#0a0908" in html                                # the Body's background stays
    assert 'name="ae-reveal-token"' in html
    assert "https://" not in html.replace("https://www.aedelgard.com", "")   # nothing fetched from outside


# ── P7: what the scripts carry, and what moved out ────────────────────────

def test_the_panel_script_carries_controls_offering_and_honest_sentences():
    js = PANEL_JS.read_text(encoding="utf-8")
    for needle in ("window.AeAedelgardKey", "aspAedelgardKey", "/api/aedk/overview",
                   "/api/aedk/regenerate", "/api/aedk/replace", "/api/keychain/reveal"):
        assert needle in js, needle
    assert "already downloaded" in js                       # what regeneration cannot undo
    assert "stores ciphertext" in js                        # the claim, and no more than it
    assert "free" in js.lower() and "www.aedelgard.com/summon" in js
    for overclaim in ("we can never read", "cannot ever read", "zero-knowledge", "military"):
        assert overclaim not in js.lower()
    assert "<script" not in js and "http://" not in js      # one file, no outside fetch


def test_keys_and_repos_and_the_older_page_no_longer_change_the_key():
    keys_js = (ROOT / "tower" / "static" / "signal-keys.js").read_text(encoding="utf-8")
    assert "/api/aedk/regenerate" not in keys_js and "/api/aedk/replace" not in keys_js
    assert '"/api/aedk"' not in keys_js                     # the older Change button is gone too
    assert "AeAedelgardKey" in keys_js                      # a pointer to the panel instead
    page = (ROOT / "tower" / "templates" / "keys.html").read_text(encoding="utf-8")
    assert "/api/aedk/regenerate" not in page and "/api/aedk/replace" not in page
    assert 'href="/key"' in page


# ── P8: in a browser ──────────────────────────────────────────────────────

def _open(client, fn, scripts, viewport=(1360, 950)):
    from _tower_page import open_page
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
            url = r.request.url
            path = "/" + url.split("/", 3)[3]
            hdrs = {}
            tok = r.request.headers.get("x-aedelgard-reveal-token")
            if tok:
                hdrs["X-Aedelgard-Reveal-Token"] = tok
            resp = client.open(path, method=r.request.method, headers=hdrs,
                               json=r.request.post_data_json if r.request.post_data else None)
            r.fulfill(status=resp.status_code, content_type="application/json",
                      body=resp.get_data(as_text=True))
        page.route("**/api/aedk**", forward)
        page.route("**/api/keychain**", forward)
        page.route("**/api/keys", forward)
        page.wait_for_selector("#sigLead[data-state]")
        return fn(page)
    return open_page("chat.html", "/", wrapped,
                     ctx={"body_version": "t", "shell_version": "", "signal_scripts": scripts,
                          "reveal_token": client.application.config["REVEAL_TOKEN"]},
                     api=api, viewport=viewport, init_script=INIT)


ALL = ["signal-bar.js", "signal-adjudicator.js", "signal-aedelgard-key.js", "signal-keys.js"]
SHOWN = ("[...document.querySelectorAll('#aeMenu .ae-item')]"
         ".filter(e => e.offsetParent !== null).map(e => e.id)")


def test_the_cog_item_is_last_and_the_panel_runs_a_regeneration(keyed, broker):
    c, dotenv = keyed

    def fn(page):
        page.locator("#aeGear").click()
        page.wait_for_selector("#aspAdjudicator")
        items = page.evaluate(SHOWN)
        page.locator("#aspAedelgardKey").click()
        page.wait_for_selector("#aedelgardKey .ak-includes li")
        before = page.locator("#aedelgardKey").inner_text()
        page.locator("#aedelgardKey .ak-regen").click()
        warning = page.locator("#aedelgardKey .ak-regen-panel").inner_text()
        page.locator("#aedelgardKey .ak-regen-go").click()
        page.wait_for_function(
            "document.querySelector('#aedelgardKey .ak-steps') && "
            "document.querySelector('#aedelgardKey .ak-steps').textContent.indexOf('Memory backed up: done') >= 0",
            timeout=30000)
        return items, before, warning, page.locator("#aedelgardKey").inner_text()
    (items, before, warning, after), errors, _ = _open(c, fn, ALL)
    assert errors == []
    assert items[-1] == "aspAedelgardKey" and "aspKeys" in items
    new = kr.env_get(dotenv, "AEDELGARD_AEDK")
    for text in (before, warning, after):
        assert OLD not in text and new not in text
    assert "accepted" in before.lower()
    assert "a_future_feature" in before                     # a feature the Body has never heard of
    assert "already downloaded" in warning
    assert new != OLD and broker.accepts(new) and not broker.accepts(OLD)
    assert "anthropic" in after.lower()                     # the keyring entries to change


def test_without_a_key_the_panel_explains_the_offer(keyless):
    c, _ = keyless

    def fn(page):
        page.locator("#aeGear").click()
        page.locator("#aspAedelgardKey").click()
        page.wait_for_selector("#aedelgardKey .ak-offer")
        return (page.locator("#aedelgardKey").inner_text(),
                page.locator("#aedelgardKey a.ak-get").get_attribute("href"),
                page.locator("#aedelgardKey .ak-regen").count())
    (text, href, regen), errors, _ = _open(c, fn, ALL)
    assert errors == []
    assert "free" in text.lower() and "ciphertext" in text.lower()
    assert href == "https://www.aedelgard.com/summon"
    assert regen == 0
