"""THE FIRST-RUN QUESTIONS in the browser (tower/static/signal-welcome.js).

A newborn synthetic body behind a real Tower: the chat page opens, the questions
appear once, and what is chosen on screen is checked against what that body
holds afterwards. The Steward and Dreamer read is stubbed (a test Tower has no
scheduler); its writes are recorded.
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

from _fidelity import DRONE, LEVEL, MODEL
from _tower_page import open_page

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ["signal-bar.js", "signal-aedelgard-key.js", "signal-welcome.js"]
INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")
SEED = (ROOT / "config" / "SOUL.md").read_text(encoding="utf-8")
PROXIED = ("**/api/first-run", "**/api/soul/choose", "**/api/next-ui/livery", "**/api/backup/preferences")


def _rhythm(key, name):
    return {"key": key, "name": name, "enabled": True, "model": None, "effective_model": "claude-fable-5-2",
            "times": "10:00/16:00 CET", "next_at": None,
            "explain": {"what": f"{name} WHAT text.", "gives": f"{name} GIVES text.", "costs": f"{name} COSTS text."}}


PANEL = {
    "rhythms": [_rhythm("steward", "Steward"), _rhythm("dreamer", "Dreamer")],
    "brain": {"model": "claude-fable-5-2", "provider": "anthropic"},
    "models": [{"id": "claude-haiku-5-5", "label": "Claude Haiku 5.5", "input_per_1m": 1.0, "output_per_1m": 5.0},
               {"id": "claude-fable-5-2", "label": "Claude Fable 5.2", "input_per_1m": 10.0, "output_per_1m": 50.0}],
}


def _newborn():
    from harness.memory import MemoryManager
    from tower.app import create_tower
    root = Path(tempfile.mkdtemp(prefix="ae-first-run-"))
    for d in ("config", "memory"):
        (root / d).mkdir()
    (root / "config" / "SOUL.md").write_text(SEED, encoding="utf-8")
    agent = MagicMock()
    agent.memory = MemoryManager(str(root / "config"), str(root / "memory"))
    agent._running_turns = set()
    agent.tools = []
    agent._current_tools = lambda: []
    agent.context_window = 200000
    return root, create_tower(agent=agent, scheduler=None).test_client()


def _open(fn, *, viewport=(1360, 950), cloud_key=False, spoken=False, panel=PANEL):
    root, client = _newborn()
    if spoken:
        (root / "memory" / "2026-11-01.md").write_text("\n- **09:00:** we talked about boats\n", encoding="utf-8")
    posts = []

    def prefs(args):
        got = client.get("/api/backup/preferences").get_json()
        got["cloud_key_present"] = cloud_key
        return got
    api = {
        "/api/history": {"history": []}, "/api/model": MODEL, "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}},
        "/api/next-ui/live": lambda args: client.get("/api/next-ui/live").get_json(),
        "/api/next-ui/livery": lambda args: client.get("/api/next-ui/livery").get_json(),
        "/api/first-run": lambda args: client.get("/api/first-run").get_json(),
        "/api/soul/gallery": lambda args: client.get("/api/soul/gallery").get_json(),
        "/api/backup/preferences": prefs,
        "/api/aedk/overview": {"has_key": False},
    }
    if panel is not None:
        api["/api/scheduler/rhythms"] = panel

    def wrapped(page):
        def proxy(r):
            req = r.request
            if req.method != "POST":
                return r.fallback()
            path = "/" + req.url.split("/", 3)[3].split("?")[0]
            posts.append((path, req.post_data_json))
            resp = client.post(path, json=req.post_data_json)
            r.fulfill(status=resp.status_code, content_type="application/json", body=resp.get_data(as_text=True))

        def rhythms(r):
            if r.request.method != "POST":
                return r.fallback()
            posts.append(("/api/scheduler/rhythms", r.request.post_data_json))
            r.fulfill(content_type="application/json", body="{}")
        for pattern in PROXIED:
            page.route(pattern, proxy)
        page.route("**/api/scheduler/rhythms", rhythms)
        page.wait_for_selector("#sigLead[data-state]")
        return fn(page)
    out, errors, _ = open_page("chat.html", "/", wrapped, api=api, viewport=viewport, init_script=INIT,
                               ctx={"body_version": "t", "shell_version": "", "signal_scripts": SCRIPTS,
                                    "steward_dreamer": True})
    return out, errors, root, client, posts


def _title(page):
    return page.locator("#aeWelcome .wl-title").inner_text()


def test_a_newborn_mind_opens_on_the_soul_question():
    def fn(page):
        page.wait_for_selector("#aeWelcome .wl-soul")
        return (_title(page), page.evaluate("[...document.querySelectorAll('#aeWelcome .wl-soul')].map(c => c.dataset.id)"),
                page.locator("#aeWelcome .wl-soul[data-id='seed']").inner_text(),
                page.locator("#aeWelcome").get_attribute("role"), page.locator("#aeWelcome .wl-count").inner_text())
    (title, ids, seed, role, count), errors, _, client, _ = _open(fn)
    assert errors == []
    assert title == "Who should your mind be?"
    assert ids == [t["id"] for t in client.get("/api/soul/gallery").get_json()["templates"]] and len(ids) == 9
    assert "default" in seed.lower()
    assert role == "dialog" and count == "1 of 4"


def test_answering_every_question_writes_each_choice_through_its_own_route():
    def fn(page):
        seen = []
        page.wait_for_selector("#aeWelcome .wl-soul")
        page.locator("#aeWelcome .wl-soul[data-id='galadriel']").click()
        page.locator("#wlNext").click()

        page.wait_for_selector("#wlRhythm-steward")
        seen.append((_title(page), page.locator("#aeWelcome").inner_text()))
        assert page.locator("#wlSwitch-dreamer").get_attribute("aria-checked") == "true"   # today's default
        page.locator("#wlSwitch-dreamer").click()
        page.locator("#wlModel-steward").select_option("claude-haiku-5-5")
        page.locator("#wlNext").click()

        page.wait_for_selector("#aeWelcome .wl-skin")
        seen.append((_title(page), page.locator("#aeWelcome").inner_text()))
        page.locator("#aeWelcome .wl-skin[data-id='forest-moss']").click()
        page.wait_for_function("document.documentElement.getAttribute('data-livery') === 'forest-moss'")
        page.locator("#wlNext").click()

        page.wait_for_selector("#wlNotNow")
        seen.append((_title(page), page.locator("#aeWelcome").inner_text()))
        page.locator("#wlNotNow").click()

        page.wait_for_selector("#wlStart")
        seen.append((_title(page), page.locator("#aeWelcome").inner_text()))
        page.locator("#wlStart").click()
        page.wait_for_selector("#aeWelcome", state="detached")
        return seen
    seen, errors, root, client, posts = _open(fn)
    assert errors == []
    (t2, rhythms), (t3, look), (t4, key), (t5, end) = seen

    assert t2 == "Should your mind work between conversations?"
    for words in ("Steward WHAT text.", "Steward GIVES text.", "Steward COSTS text.", "Dreamer COSTS text."):
        assert words in rhythms
    assert t3 == "Pick a look." and "Forest Moss" in look
    assert t4 == "Optional: a backup off this machine."
    assert "$3/month" in key and "Local use does not need it" in key and "only time you will be asked" in key
    assert t5 == "Your mind is ready." and "Steward & Dreamer" in end and "Aedelgard key" in end

    gal = (ROOT / "config" / "soul_templates" / "galadriel.md").read_text(encoding="utf-8")
    assert (root / "config" / "SOUL.md").read_text(encoding="utf-8") == gal
    assert ("/api/scheduler/rhythms", {"dreamer_enabled": False, "steward_model": "claude-haiku-5-5"}) in posts
    assert client.get("/api/next-ui/livery").get_json()["active"] == "forest-moss"
    assert client.get("/api/backup/preferences").get_json()["preference"]["mode"] == "dismissed"
    assert json.loads((root / "config" / "first_run.json").read_text(encoding="utf-8"))["done"] is True
    assert client.get("/api/first-run").get_json() == {"due": False}


def test_skip_setup_leaves_every_default_and_never_asks_again():
    def fn(page):
        page.wait_for_selector("#aeWelcome .wl-soul")
        page.locator("#wlSkipAll").click()
        page.wait_for_selector("#aeWelcome", state="detached")
    _, errors, root, client, posts = _open(fn)
    assert errors == []
    assert [p for p, _ in posts] == ["/api/first-run"]
    assert (root / "config" / "SOUL.md").read_text(encoding="utf-8") == SEED
    assert not (root / "soul_archive").exists()
    assert client.get("/api/next-ui/livery").get_json()["active"] == "obsidian-gold"
    assert client.get("/api/backup/preferences").get_json()["preference"]["mode"] == "undecided"
    assert client.get("/api/first-run").get_json() == {"due": False}


def test_skipping_each_step_in_turn_changes_no_setting():
    def fn(page):
        page.wait_for_selector("#aeWelcome .wl-soul")
        page.locator("#aeWelcome .wl-soul[data-id='cat']").click()     # picked, then skipped
        for _ in range(3):
            page.locator("#wlSkip").click()
        page.wait_for_selector("#wlNotNow")
        assert page.locator("#wlSkip").count() == 0                    # "Not now" is this step's skip
        page.locator("#wlNotNow").click()
        page.wait_for_selector("#wlStart")
        page.locator("#wlStart").click()
        page.wait_for_selector("#aeWelcome", state="detached")
    _, errors, root, client, posts = _open(fn)
    assert errors == []
    # the only writes: the offer was declined, and the questions were shown
    assert posts == [("/api/backup/preferences", {"mode": "dismissed"}), ("/api/first-run", {"done": True})]
    assert (root / "config" / "SOUL.md").read_text(encoding="utf-8") == SEED
    assert client.get("/api/next-ui/livery").get_json()["active"] == "obsidian-gold"


def test_a_look_tried_and_then_skipped_is_put_back():
    def fn(page):
        page.wait_for_selector("#aeWelcome .wl-soul")
        page.locator("#wlSkip").click()
        page.locator("#wlSkip").click()
        page.wait_for_selector("#aeWelcome .wl-skin")
        page.locator("#aeWelcome .wl-skin[data-id='starlight-silver']").click()
        page.wait_for_function("document.documentElement.getAttribute('data-livery') === 'starlight-silver'")
        page.locator("#wlSkip").click()
        page.wait_for_function("document.documentElement.getAttribute('data-livery') === 'obsidian-gold'")
    _, errors, _, client, _ = _open(fn)
    assert errors == []
    assert client.get("/api/next-ui/livery").get_json()["active"] == "obsidian-gold"


def test_a_mind_that_has_been_spoken_to_sees_nothing():
    def fn(page):
        page.wait_for_timeout(600)
        return page.locator("#aeWelcome").count()
    count, errors, root, _, posts = _open(fn, spoken=True)
    assert errors == [] and count == 0 and posts == []
    assert not (root / "config" / "first_run.json").exists()


def test_someone_who_already_holds_an_aedelgard_key_is_not_offered_one():
    def fn(page):
        page.wait_for_selector("#aeWelcome .wl-soul")
        count = page.locator("#aeWelcome .wl-count").inner_text()
        for _ in range(3):
            page.locator("#wlSkip").click()
        page.wait_for_selector("#wlStart")
        return count, page.locator("#wlNotNow").count()
    (count, offers), errors, _, _, _ = _open(fn, cloud_key=True)
    assert errors == [] and count == "1 of 3" and offers == 0


def test_a_body_that_reports_no_rhythms_drops_that_question():
    def fn(page):
        page.wait_for_selector("#aeWelcome .wl-soul")
        page.locator("#wlSkip").click()
        page.wait_for_selector("#aeWelcome .wl-skin")
        return page.locator("#aeWelcome .wl-count").inner_text()
    count, errors, _, _, _ = _open(fn, panel=None)
    assert errors == [] and count == "2 of 3"


def test_see_what_it_includes_ends_the_questions_and_opens_the_key_panel():
    def fn(page):
        page.wait_for_selector("#aeWelcome .wl-soul")
        for _ in range(3):
            page.locator("#wlSkip").click()
        page.locator("#wlSeeKey").click()
        page.wait_for_selector("#aeWelcome", state="detached")
        page.wait_for_selector("#mayaViewAedelgardKey")
    _, errors, root, client, _ = _open(fn)
    assert errors == []
    assert (root / "config" / "first_run.json").exists()
    assert client.get("/api/backup/preferences").get_json()["preference"]["mode"] == "undecided"


def test_the_questions_fit_a_phone():
    def fn(page):
        page.wait_for_selector("#aeWelcome .wl-soul")
        return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    fits, errors, _, _, _ = _open(fn, viewport=(390, 844))
    assert errors == [] and fits
