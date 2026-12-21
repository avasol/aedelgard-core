"""Browser acceptance: the Skills page (tower/static/signal-skills.js).

In real Chromium (open_page), with signal-skills.js loaded, Knowledge > Skills:
  - gives each skill an emblem picked from its name;
  - benches a skill in one click, and removes one only after asking;
  - offers no remove on an extension's skill.
Without the script the door says the page did not load, and draws nothing else.
The Identity & Soul page these skills used to live on is retired: no door opens it.
"""
from __future__ import annotations

import json

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page



def _skill(slug, trigger, **over):
    row = {"slug": slug, "version": "1", "status": "active", "trigger": trigger, "benched": False,
           "in_prompt": True, "index_tokens": 14, "playbook_tokens": 400, "source": ""}
    row.update(over)
    return row


def _state():
    return {
        "skills": [
            _skill("architecture-schematic", "Draw the system before changing it"),
            _skill("audit_ui_panels", "Walk every panel **before** a release"),
            _skill("azure_devops_pat", "Rotate the access token"),
            _skill("morning_ritual", "Greet the day"),
            _skill("aedelgard-voice:speak", "Say it aloud", source="aedelgard-voice", forked=False),
        ],
    }


def _api(state):
    return {
        "/api/history": {"history": history()},
        "/api/model": MODEL,
        "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL,
        "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False},
        "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}},
        "/api/activity": {"brain_busy": False, "next_action": {"state": "waiting_user", "owner": "user"}},
        "/api/next-ui/live": {"triad": {}},
        "/api/lodge": lambda args: {"skills": state["skills"]},
        "/api/lodge/bench": lambda args: {"ok": True, "skills": state["skills"]},
        "/api/lodge/remove": lambda args: {"ok": True, "skills": state["skills"]},
        "/api/scars": {"scars": [], "drafts": [], "max": 12},
        "/api/guard-mcp": {"enabled": False, "running": False, "port": None, "url": None},
    }


SCRIPTS = {"signal_scripts": ["signal-bar.js", "signal-skills.js"]}


def _open(fn, state, posts):
    def wrapped(page):
        def on_request(req):                      # the stubbed body applies each write before answering
            if req.method != "POST":
                return
            body = json.loads(req.post_data or "{}")
            path = req.url.split("//", 1)[1].split("/", 1)[1].split("?")[0]
            if path == "api/lodge/bench":
                for s in state["skills"]:
                    if s["slug"] == body["slug"]:
                        s["benched"], s["in_prompt"] = body["benched"], not body["benched"]
            elif path == "api/lodge/remove":
                state["skills"] = [s for s in state["skills"] if s["slug"] != body["slug"]]
            else:
                return
            posts.append((path, body))
        page.on("request", on_request)
        page.evaluate("document.querySelector(\"#triadTabs [data-pillar='knowledge']\").click();"
                      "document.querySelector(\"#mayaSidebar [data-door='skills']\").click()")
        page.wait_for_selector("#mind-skills .mi-skill")
        return fn(page)
    return open_page(wrapped, api=_api(state), viewport=(1360, 950), ctx=SCRIPTS)


def test_the_skills_page_shows_every_skill_with_its_emblem():
    def fn(page):
        title = page.locator("#mayaViewSkills .mwc-title").inner_text()
        icons = page.evaluate("Object.fromEntries([...document.querySelectorAll('.mi-skill')].map("
                              "e => [e.dataset.slug, e.querySelector('.mi-emblem svg').dataset.icon]))")
        skills_text = page.locator("#mind-skills").inner_text()
        ext_del = page.locator(".mi-skill[data-slug='aedelgard-voice:speak'] .mi-del").count()
        overflow = page.evaluate("document.documentElement.scrollWidth > innerWidth")
        page.locator("#mindSkillFilter").fill("azure")
        shown = page.evaluate("[...document.querySelectorAll('.mi-skill')].filter(e => !e.hidden).map(e => e.dataset.slug)")
        old_door = page.locator("#mayaSidebar [data-door='your_mind']").count()
        return title, icons, skills_text, ext_del, overflow, shown, old_door

    out, errors, _ = _open(fn, _state(), [])
    title, icons, skills_text, ext_del, overflow, shown, old_door = out
    assert errors == [], errors
    assert title == "Skills"
    assert icons == {"architecture-schematic": "blueprint", "audit_ui_panels": "check", "azure_devops_pat": "cloud",
                     "morning_ritual": "spark", "aedelgard-voice:speak": "spark"}
    assert "5 skills · 5 in the prompt" in skills_text and "**" not in skills_text
    assert "from aedelgard-voice" in skills_text
    assert ext_del == 0, "an extension's skill is benched, never removed here"
    assert not overflow
    assert shown == ["azure_devops_pat"]
    assert old_door == 0


def test_a_skill_is_benched_in_one_click_and_removed_only_after_asking():
    posts = []

    def fn(page):
        row = ".mi-skill[data-slug='audit_ui_panels']"
        page.locator(f"{row} .mi-switch").click()
        page.wait_for_selector(f"{row}.benched .mi-switch[aria-checked='false']")
        benched_sub = page.locator("#mind-skills .mi-sub").inner_text()

        page.locator(f"{row} .mi-del").click()
        focused = page.evaluate("document.activeElement.className")
        page.locator(f"{row} .mi-no").click()                       # declined: nothing is sent
        declined = page.locator(f"{row} .mi-confirm").count(), len(posts)

        page.locator(f"{row} .mi-del").click()
        page.locator(f"{row} .mi-yes").click()
        page.wait_for_function("!document.querySelector(\".mi-skill[data-slug='audit_ui_panels']\")")
        return benched_sub, focused, declined, page.locator(".mi-skill").count()

    (benched_sub, focused, declined, left), errors, _ = _open(fn, _state(), posts)
    assert errors == [], errors
    assert "1 benched" in benched_sub and "4 in the prompt" in benched_sub
    assert focused == "mi-no", "the safe answer holds the focus"
    assert declined == (0, 1)
    assert posts == [("api/lodge/bench", {"slug": "audit_ui_panels", "benched": True}),
                     ("api/lodge/remove", {"slug": "audit_ui_panels"})]
    assert left == 4


def test_without_the_script_the_door_says_so():
    def fn(page):
        page.evaluate("document.querySelector(\"#triadTabs [data-pillar='knowledge']\").click();"
                      "document.querySelector(\"#mayaSidebar [data-door='skills']\").click()")
        page.wait_for_selector("#mayaViewSkills .mwc-note")
        return page.locator("#mayaViewSkills").inner_text(), page.locator("#mayaViewSkills .mwc-card").count()

    (text, cards), errors, _ = open_page(fn, api=_api(_state()), viewport=(1360, 950))
    assert errors == [], errors
    assert "did not load" in text and cards == 0


def test_each_own_skill_shows_its_evidence_and_an_offer_stands_out():
    """EVIDENCE (harness/evidence.py): how often the mind opened or ran it, and
    an offer to retire it after 30 days unused."""
    state = _state()
    state["skills"][0]["evidence"] = {"line": "Opened 4 times, run once, last on 2026-12-18.", "offer": None}
    state["skills"][3]["evidence"] = {"line": "Opened twice, last on 2026-10-01. Unused for 80 days. "
                                              "Offered for retirement.", "offer": "retire"}

    def fn(page):
        return page.evaluate("Object.fromEntries([...document.querySelectorAll('.mi-skill')].map(e => {"
                             " const v = e.querySelector('.mi-evidence');"
                             " return [e.dataset.slug, v ? [v.textContent, v.classList.contains('offered')] : null]; }))")

    out, errors, _ = _open(fn, state, [])
    assert errors == [], errors
    assert out["architecture-schematic"] == ["Opened 4 times, run once, last on 2026-12-18.", False]
    assert out["morning_ritual"][1] is True and "Offered for retirement." in out["morning_ritual"][0]
    assert out["audit_ui_panels"] is None, "no evidence, no line"
