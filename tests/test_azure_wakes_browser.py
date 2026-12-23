"""AZURE DEVOPS WAKES in the browser: connected on Keys, ruled in Routines next
to GitHub's. A real Tower on a synthetic local keyring answers /api/azure/*;
nothing reaches Azure DevOps. Set AE_SHOTS=<folder> to keep screenshots."""
from __future__ import annotations

import json

import pytest

from harness import azure_wake as aw
from harness import keyring as kr
from harness import local_keyring as lk
from test_github_wakes_browser import _open, _routines, _shot

PAT = "azdo-synthetic-pat-0000000000000000000000000000"


@pytest.fixture
def body(tmp_path, monkeypatch):
    from tower.app import create_tower
    for var in ("AEDELGARD_AEDK", "AEDELGARD_GITHUB_WAKE", "AEDELGARD_AZURE_WAKE", "AZURE_DEVOPS_WEBHOOK_SECRET", "AEDELGARD_AZURE_WAKE_CAP_USD",
                "AZURE_DEVOPS_PAT", "AZURE_DEVOPS_EXT_PAT"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    (tmp_path / "consent.json").write_text(json.dumps({"accepted": True}))
    lk.save(tmp_path / ".env", kr.set_github_account({}, account="work", token="ghp_synthetic0000000000000000000000004", user="octo"))
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    aw.configure(tmp_path)
    monkeypatch.setattr(aw, "month_spend", lambda root=None: 0.17)
    yield app.test_client(), tmp_path
    aw.configure(None)


def test_connect_azure_on_keys_then_rule_it_in_routines(body):
    client, root = body

    def fn(page):
        page.locator("#aeGear").click()
        page.locator("#aspKeys").click()
        box = page.locator("#kcAzureWake")
        box.wait_for()
        page.wait_for_function("document.querySelector('#kcAzureWake p').textContent.length > 0")
        off = box.locator("p").first.inner_text()
        box.locator("select").first.select_option("poll")
        box.locator("input[type=number]").fill("4")
        box.locator("input[type=password]").first.fill(PAT)
        box.locator("button.kc-save").click()
        page.wait_for_function("document.querySelector('#kcAzureWake .kc-note').textContent.indexOf('on') > -1")
        box.scroll_into_view_if_needed()
        _shot(page, "keys-azure-wakes")
        on = box.locator("p").first.inner_text()
        _routines(page)
        page.wait_for_selector("#whAzure .wh-rule")
        green = page.locator("#whAzure .wh-rule[data-rule='checks_green'] select")
        green.select_option("merge")
        page.wait_for_selector("#whAzure .wh-rule[data-rule='checks_green'][data-then='merge']")
        page.locator("#whAzure").scroll_into_view_if_needed()
        _shot(page, "routines-azure-rules")
        return off, on, page.locator("#aeWhenView").inner_text()
    (off, on, rules), errors, _ = _open(client, fn)
    assert errors == []
    assert off.startswith("Off.") and "stays yours" in off
    assert on.startswith("On, asking Azure DevOps every 5 minutes") and "$0.17 of $4.00" in on
    assert "When a run of a pipeline you watch succeeds," in rules
    saved = aw.settings(root)
    assert saved["door"] == "poll" and saved["cap_usd"] == 4.0 and saved["rules"] == {"checks_green": "merge"}
    assert lk.load(root / ".env")[aw.PAT_SLOT]["key"] == PAT and aw.ready() and aw.token() == PAT
    assert PAT not in (root / "azure" / "settings.json").read_text()


def test_the_azure_webhook_door_says_how_to_set_the_service_hook(body):
    client, root = body

    def fn(page):
        page.locator("#aeGear").click()
        page.locator("#aspKeys").click()
        box = page.locator("#kcAzureWake")
        box.wait_for()
        box.locator("select").first.select_option("webhook")
        box.locator("input[type=number]").fill("3")
        box.get_by_role("button", name="Make one").click()
        made = box.locator("input[type=text]").input_value()
        box.locator("button.kc-save").click()
        page.wait_for_function("document.querySelector('#kcAzureWake .kc-note').textContent.indexOf('on') > -1")
        return made, box.inner_text()
    (made, text), errors, _ = _open(client, fn)
    assert errors == [] and len(made) == 48
    assert lk.load(root / ".env")[aw.SECRET_SLOT]["key"] == made
    assert "/api/azure/webhook" in text and "Build completed" in text and "Basic authentication" in text
