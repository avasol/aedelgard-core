"""THE SHADOW SHELL IS GONE (2026-11-20).

The old "uniform" sidebar (Tower, Palace, Backups, Media, Scars, a "Ledger"
group of Manifest, Fold, Delta and Briefs, then Keys), its command palette and
its status strip were injected into every standalone page, and the chat shell
still led out to it. The chat shell replaced it: no page carries it now, nothing
in the shell leaves /chat for an old page, and each page that keeps a function
of its own still has a plain way back to chat. The unused /loading splash is gone."""
from __future__ import annotations

import re
from pathlib import Path

from _tower_page import open_page
from test_chat_recall_link_browser import API as RECALL_API, INIT as RECALL_INIT
from test_signal_bar_browser import LIVE, _open_shell

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "tower" / "templates"
OLD_PAGES = ("/manifest", "/fold", "/delta", "/drone/briefs")


def test_no_page_carries_the_old_shell_and_its_code_is_gone():
    for page in TEMPLATES.glob("*.html"):
        src = page.read_text(encoding="utf-8")
        assert "ae-uniform-nav" not in src and "ae-uniform-link" not in src, page.name
    js = (ROOT / "tower/static/aedelgard-nav.js").read_text(encoding="utf-8")
    for gone in ("ROUTES", "createNavElement", "createCommandPalette", "fetchCanopyStatus", "aeCmdPalette", "aeUniformStatus"):
        assert gone not in js, gone
    css = (ROOT / "tower/static/aedelgard-uniform.css").read_text(encoding="utf-8")
    for gone in (".ae-uniform-nav", ".ae-uniform-link", ".ae-cmd-palette", ".ae-skin-chip", ".ae-side-pages",
                 ".ae-uniform-page", ".ae-nav-brand", ".ae-nav-links", ".ae-nav-group"):
        assert gone not in css, gone


def test_every_standalone_page_keeps_a_way_back_to_chat():
    for page in TEMPLATES.glob("*.html"):
        if page.name in ("chat.html", "setup.html"):
            continue
        src = page.read_text(encoding="utf-8")
        assert 'href="/chat"' in src, f"{page.name} has no way back to chat"
    css = (ROOT / "tower/static/aedelgard-uniform.css").read_text(encoding="utf-8")
    assert "body.ae-embedded .footnav" in css          # framed in the shell, a page never offers a second chat


def test_the_loading_splash_is_gone():
    from tower.app import create_tower
    c = create_tower(agent=None, scheduler=None).test_client()
    for path in ("/loading", "/api/boot/events", "/api/boot/status"):
        assert c.get(path).status_code == 404, path
    assert not (TEMPLATES / "loading.html").exists()


def test_body_status_no_longer_sends_you_to_old_pages(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_CONFIG_DIR", str(tmp_path / "config"))
    from tower.app import create_tower
    rep = create_tower(agent=None, scheduler=None).test_client().get("/api/status").get_json()["report"]
    for path in OLD_PAGES:
        assert "](" + path + ")" not in rep, path


def test_the_sidebar_lists_its_doors_once_in_chat_html():
    """chat.html is the one list of doors; the dead Evidence door and the
    duplicate pillar list in harness/workspace_live.py are gone."""
    chat = (TEMPLATES / "chat.html").read_text(encoding="utf-8")
    doors = re.findall(r'<button type="button" data-door="([a-z_]+)" data-pillar="([a-z]+)"[^>]*>([^<]+)<', chat)
    by_pillar = {}
    for door, pillar, label in doors:
        by_pillar.setdefault(pillar, []).append(label)
    assert by_pillar["mind"] == ["Chat", "Mission", "Persona", "Prompt Studio", "Brain &amp; Drone"]
    assert by_pillar["memory"] == ["Routines", "Palace", "Timeline &amp; Recall", "Vault &amp; Backups"]
    assert by_pillar["knowledge"] == ["Skills", "Scars &amp; Grafts", "Media"]
    live = (ROOT / "harness" / "workspace_live.py").read_text(encoding="utf-8")
    assert "_TRIAD_PILLARS" not in live


def test_settings_and_help_leads_nowhere_old():
    live = dict(LIVE)
    live["connections"] = {"surfaces": [{"href": p, "title": p} for p in ("/",) + OLD_PAGES]}

    def fn(page):
        page.route("**/api/next-ui/live", lambda r: r.fulfill(content_type="application/json", body=__import__("json").dumps(live)))
        page.locator("#aeGear").click()
        page.locator("#aeOpenSettings").click()
        page.wait_for_selector("#mayaViewSettings [data-open-view='status']")
        page.wait_for_timeout(300)
        return page.evaluate("[...document.querySelectorAll('#mayaWorkspaceCanvas a[href]')].map(a => a.getAttribute('href'))")
    hrefs, errors, _ = _open_shell(fn)
    assert errors == []
    assert not [h for h in hrefs if h == "/" or h.startswith(OLD_PAGES)], hrefs


def test_a_recall_link_opens_the_palace_inside_the_shell():
    def fn(page):
        page.wait_for_selector("button.ts-details")
        page.locator("button.ts-details").nth(0).click()
        page.locator(".turn-details a.recall-link").click()
        page.wait_for_selector("#mayaWorkspaceCanvas iframe.maya-embed-frame")
        return (page.locator("#mayaWorkspaceCanvas iframe.maya-embed-frame").get_attribute("src"), page.url,
                page.evaluate("document.querySelector(\"#triadTabs [data-pillar='memory']\").classList.contains('active')"))
    (src, url, memory_tab), errors, _ = open_page("chat.html", "/", fn, ctx={"body_version": "t", "shell_version": ""},
                                                  api=RECALL_API, viewport=(1280, 900), init_script=RECALL_INIT)
    assert errors == []
    assert src == "/palace?embed=1#t=t-1" and url.endswith("/") and memory_tab


def test_the_shell_opens_tower_pages_in_place_never_by_leaving():
    chat = (TEMPLATES / "chat.html").read_text(encoding="utf-8")
    walk = re.search(r'<a href="/palace"[^>]*>', chat).group(0)
    assert "AeOpenPage" in walk                                        # "Walk the palace in 3D"
    assert re.search(r"o\.href[\s\S]{0,200}AeOpenPage\(o\.href\)", chat)  # a guide from /model add or /coms
    nav = (ROOT / "tower/static/aedelgard-nav.js").read_text(encoding="utf-8")
    assert "window.AeOpenPage" in nav and "The rest of the Tower" not in nav
