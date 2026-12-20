"""First-run setup tells a new user what they need, and the local door works.

Three things this pins (2026-12-13):
  1. A new user is never offered the Aedelgard key as a brain. The hosted
     "Aedelgard" card appears in step 2 only after a key is connected in step 1;
     the key box itself stays visible but optional.
  2. The page says up front that a pay-as-you-go API key is needed and that a
     chat subscription is not one.
  3. The Local / Ollama door can be finished: it has an endpoint and a model
     name field, and Awaken writes a working local slot. Before this, the local
     card had no models and no endpoint field, so Awaken always failed with
     "Enter the endpoint and model name."
Also: GET /api/setup/models lists the current text models by provider.
"""
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tower.app import create_tower

ROOT = Path(__file__).resolve().parent.parent
SETUP_HTML = ROOT / "tower" / "templates" / "setup.html"


def _app(tmp_path, monkeypatch):
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AEDELGARD_OFFLINE", "1")
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app


def test_page_states_api_key_not_subscription():
    html = SETUP_HTML.read_text(encoding="utf-8")
    assert 'id="whatYouNeed"' in html
    assert "pay-as-you-go API key" in html
    assert "A chat subscription is not an API key." in html
    assert "you don't need an Aedelgard key to use Aedelgard" in html
    # The "what you need" box comes before the optional key box.
    assert html.index('id="whatYouNeed"') < html.index('id="doorExisting"')


def test_setup_models_lists_text_models_by_provider(tmp_path, monkeypatch):
    client = _app(tmp_path, monkeypatch).test_client()
    j = client.get("/api/setup/models").get_json()
    ids = [p["id"] for p in j["providers"]]
    assert ids and ids[0] == "anthropic"
    assert j["total"] == sum(len(p["models"]) for p in j["providers"])
    for p in j["providers"]:
        assert p["name"] and p["models"]
        assert len(p["models"]) == len(set(p["models"]))


def test_new_user_finishes_setup_on_ollama_in_browser(tmp_path, monkeypatch):
    sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
    from harness import local_keyring as lk

    client = _app(tmp_path, monkeypatch).test_client()
    errors, posted = [], []

    def dispatch(route):
        from urllib.parse import urlsplit
        req = route.request
        parsed = urlsplit(req.url)
        if parsed.hostname != "body.test":
            route.abort()
            return
        if parsed.path == "/api/relaunch":
            route.fulfill(status=200, content_type="application/json", body='{"status":"ok"}')
            return
        if parsed.path == "/api/setup" and req.method == "POST":
            posted.append(req.post_data_json)
        with patch("httpx.get", return_value=MagicMock(status_code=200, json=lambda: {})), \
             patch("httpx.post", return_value=MagicMock(status_code=200, json=lambda: {})):
            r = client.open(parsed.path + ("?" + parsed.query if parsed.query else ""),
                            method=req.method, data=req.post_data,
                            content_type=req.headers.get("content-type"))
        route.fulfill(status=r.status_code, headers=dict(r.headers), body=r.get_data())

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        page = browser.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", dispatch)
        page.goto("http://body.test/setup")

        # The model list opens from the first screen.
        page.locator("#modelsToggle").click()
        page.wait_for_selector("#modelsPanel .chip")
        assert "Anthropic" in page.locator("#modelsPanel").inner_text()

        page.locator("#consent").check()
        page.locator("#btnProceedToBrain").click()
        # No Aedelgard key connected: no hosted Aedelgard brain card.
        page.wait_for_selector(".provider-card")
        names = page.locator(".provider-card .prov-title span:first-child").all_inner_texts()
        assert "Aedelgard" not in names
        assert "Any other model" in names

        page.locator(".provider-card").filter(has_text="Local / Ollama").click()
        assert page.locator("#endpointUrl").input_value() == "http://localhost:11434/v1"
        page.locator("#endpointModel").fill("llama3.2")
        page.locator("#btnVerifyKey").click()
        page.locator("#btnToCapabilities:not([disabled])").wait_for()
        page.locator("#btnToCapabilities").click()
        page.locator("#btnAwaken").click()
        page.locator("#msg3.ok").wait_for()
        browser.close()

    assert not errors
    assert posted and posted[-1]["provider"] == "local"
    assert posted[-1]["model"] == "llama3.2"
    assert posted[-1]["base_url"] == "http://localhost:11434/v1"
    assert lk.configured(tmp_path / ".env")


@pytest.mark.parametrize("provider", ["mistral", "nebius", "berget"])
def test_setup_accepts_european_providers_without_an_aedelgard_key(tmp_path, monkeypatch, provider):
    """Mistral, Nebius and Berget are offered on the first-run screen, so
    /api/setup must write them as a local slot like the other providers."""
    from harness import local_keyring as lk

    client = _app(tmp_path, monkeypatch).test_client()
    names = [p["id"] for p in client.get("/api/setup/aedelsten").get_json()["providers"]]
    assert provider in names
    with patch("harness.key_health.probe", return_value=("ok", "")):
        r = client.post("/api/setup", json={"consent": True, "provider": provider,
                                            "key": "synthetic-test-key-123", "model": "m-1"})
    assert r.status_code == 200, r.get_json()
    ring = lk.load(tmp_path / ".env")
    assert ring[provider]["model"] == "m-1"


def test_each_provider_card_says_where_the_words_go(tmp_path, monkeypatch):
    """The first-run cards carry the same line as the chat's chips (harness/word_route.py)."""
    monkeypatch.delenv("LOCAL_BASE_URL", raising=False)
    monkeypatch.delenv("BERGET_BASE_URL", raising=False)
    client = _app(tmp_path, monkeypatch).test_client()
    words = {p["id"]: p.get("words") for p in client.get("/api/setup/aedelsten").get_json()["providers"]}
    assert words["local"]["line"] == "stays on this machine"
    assert words["berget"]["line"] == "sent to Berget AI · in Europe"
    assert words["anthropic"]["line"] == "sent to Anthropic · region unknown"
