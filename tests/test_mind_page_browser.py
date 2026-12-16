"""Browser acceptance: the Mind page (tower/static/signal-mind.js).

In real Chromium (open_page), with signal-mind.js loaded, the Identity & Soul door:
  - draws Identity & voice, Prompt, Skills and Lessons, and no Dreams card;
    Dreams and the Steward are a pointer that opens the Memory pillar;
  - shows the soul's words without markdown marks;
  - gives each skill an emblem picked from its name;
  - benches a skill in one click, and removes one only after asking;
  - offers no remove on an extension's skill;
  - retires a lesson only after asking.
The older five-card grid is retired: without the script the door says the page
did not load, and draws nothing else.
"""
from __future__ import annotations

import json

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page

LIVE = {"your_mind": {"cards": [
    {"id": "identity", "title": "Identity & voice", "summary": "_You are new._",
     "detail": "# Soul\n\n_You are new. You have a name your companion will give you._\n\n"
               "> _\"To strive, to seek, to find, and not to yield.\"_ — Tennyson\n\n"
               "Let that be the temper you grow from: **curious, unyielding, honest before agreeable.**\n"},
]}, "triad": {"skills": []}}

ANATOMY = {"layers": [
    {"id": "constitution", "title": "Constitution", "locked": True, "switchable": False, "included": True, "chars": 6000},
    {"id": "soul", "title": "Identity & voice", "locked": False, "switchable": True, "included": True, "chars": 3000},
    {"id": "skills", "title": "Skill index", "locked": False, "switchable": True, "included": True, "chars": 1000},
    {"id": "armoury", "title": "Armoury index", "locked": False, "switchable": True, "included": False, "chars": 900},
]}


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
        "scars": [
            {"id": "S001", "date": "2026-11-01", "corridor": "", "text": "Check the baseline before blaming the change."},
            {"id": "S002", "date": "2026-11-09", "corridor": "release", "text": "Never cut a version on a red gate."},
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
        "/api/next-ui/live": LIVE,
        "/api/prompt/anatomy": ANATOMY,
        "/api/lodge": lambda args: {"skills": state["skills"]},
        "/api/lodge/bench": lambda args: {"ok": True, "skills": state["skills"]},
        "/api/lodge/remove": lambda args: {"ok": True, "skills": state["skills"]},
        "/api/scars": lambda args: {"scars": state["scars"], "drafts": [], "max": 12},
        "/api/scars/retire": lambda args: {"ok": True, "scars": state["scars"], "max": 12},
        "/api/scheduler/rhythms": {"rhythms": []},
        "/api/guard-mcp": {"enabled": False, "running": False, "port": None, "url": None},
    }


SCRIPTS = {"signal_scripts": ["signal-bar.js", "signal-mind.js", "signal-rhythms.js"], "steward_dreamer": True}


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
            elif path == "api/scars/retire":
                state["scars"] = [s for s in state["scars"] if s["id"] != body["id"]]
            else:
                return
            posts.append((path, body))
        page.on("request", on_request)
        page.locator("#mayaSidebar [data-door='your_mind']").click()
        page.wait_for_selector("#mind-skills .mi-skill")
        page.wait_for_selector("#mind-lessons .mi-lesson")
        page.wait_for_selector("#mind-prompt .mi-chip")
        page.wait_for_selector("#mind-identity .mi-quote")
        return fn(page)
    return open_page(wrapped, api=_api(state), viewport=(1360, 950), ctx=SCRIPTS)


def test_the_mind_page_shows_four_sections_and_points_dreams_at_memory():
    def fn(page):
        titles = page.evaluate("[...document.querySelectorAll('#aeMindView .mi-title')].map(e => e.textContent)")
        identity = page.locator("#mind-identity").inner_text()
        icons = page.evaluate("Object.fromEntries([...document.querySelectorAll('.mi-skill')].map("
                              "e => [e.dataset.slug, e.querySelector('.mi-emblem svg').dataset.icon]))")
        skills_text = page.locator("#mind-skills").inner_text()
        chips = page.evaluate("[...document.querySelectorAll('#mind-prompt .mi-chip')].map(e => e.textContent)")
        segs = page.locator("#mind-prompt .mi-seg").count()
        ext_del = page.locator(".mi-skill[data-slug='aedelgard-voice:speak'] .mi-del").count()
        overflow = page.evaluate("document.documentElement.scrollWidth > innerWidth")
        page.locator("#mindSkillFilter").fill("azure")
        shown = page.evaluate("[...document.querySelectorAll('.mi-skill')].filter(e => !e.hidden).map(e => e.dataset.slug)")
        page.locator("#mind-moved button").click()
        page.wait_for_selector("#mayaViewRhythms")
        pillar = page.evaluate("document.querySelector('#triadTabs [data-pillar].active').getAttribute('data-pillar')")
        return titles, identity, icons, skills_text, chips, segs, ext_del, overflow, shown, pillar

    out, errors, _ = _open(fn, _state(), [])
    titles, identity, icons, skills_text, chips, segs, ext_del, overflow, shown, pillar = out
    assert errors == [], errors
    assert titles == ["Identity & voice", "Prompt", "Skills", "Lessons", "Files"]
    assert "You are new. You have a name your companion will give you." in identity
    assert "honest before agreeable." in identity
    for mark in ("**", "_", ">", "#"):
        assert mark not in identity, f"markdown mark {mark!r} shown in the soul's words"
    assert icons == {"architecture-schematic": "blueprint", "audit_ui_panels": "check", "azure_devops_pat": "cloud",
                     "morning_ritual": "spark", "aedelgard-voice:speak": "spark"}
    assert "5 skills · 5 in the prompt" in skills_text and "**" not in skills_text
    assert "from aedelgard-voice" in skills_text
    assert chips == ["Constitution60%", "Identity & voice30%", "Skill index10%", "Armoury indexoff"]
    assert segs == 3
    assert ext_del == 0, "an extension's skill is benched, never removed here"
    assert not overflow
    assert shown == ["azure_devops_pat"]
    assert pillar == "memory"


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


def test_a_lesson_is_retired_only_after_asking():
    posts = []

    def fn(page):
        before = page.locator("#mind-lessons .mi-sub").inner_text()
        page.locator(".mi-lesson[data-id='S001'] .mi-del").click()
        asked = len(posts)
        page.locator(".mi-lesson[data-id='S001'] .mi-yes").click()
        page.wait_for_function("!document.querySelector(\".mi-lesson[data-id='S001']\")")
        return before, asked, page.locator("#mind-lessons .mi-sub").inner_text(), page.locator("#mind-lessons .mi-pips i.on").count()

    (before, asked, after, pips), errors, _ = _open(fn, _state(), posts)
    assert errors == [], errors
    assert before.startswith("2 of 12") and after.startswith("1 of 12") and pips == 1
    assert asked == 0
    assert posts == [("api/scars/retire", {"id": "S001"})]


def test_without_the_script_the_door_says_so_and_draws_no_old_grid():
    def fn(page):
        page.locator("#mayaSidebar [data-door='your_mind']").click()
        page.wait_for_selector("#mayaViewYourMind .mwc-note")
        return page.locator("#mayaViewYourMind").inner_text(), page.locator("#mayaViewYourMind .mwc-card").count()

    (text, cards), errors, _ = open_page(fn, api=_api(_state()), viewport=(1360, 950))
    assert errors == [], errors
    assert "did not load" in text and cards == 0
