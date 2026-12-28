"""THE REVIEW in the shell: the drop-down that says how many scars wait
(tower/static/signal-scar-review.js) and the one-at-a-time review it opens
(tower/static/signal-scars.js), against a real Tower with an invented mind."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page
from harness import graft, scars

LINES = ("- [S003 | promoted 2026-09-02 | corridor: release] Before a <b>release</b> -> run the gate.\n"
         "- [S007 | promoted 2026-12-15] Before git push -> check for private names.\n")
INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")
S003 = {"id": "S003", "date": "2026-09-02", "corridor": "release", "text": "Before a release -> run the gate.", "draft": None}


@pytest.fixture
def body(tmp_path, monkeypatch):
    for d in ("config", "memory", "skills"):
        (tmp_path / d).mkdir()
    (tmp_path / "config" / "SCARS.md").write_text(f"{scars.BEGIN}\n{LINES}{scars.END}\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_SCARS_FILE", str(tmp_path / "config" / "SCARS.md"))
    monkeypatch.setenv("AEDELGARD_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("AEDELGARD_SKILLS_DIR", str(tmp_path / "skills"))
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("MEMPALACE_PATH", str(tmp_path / "no-palace"))
    monkeypatch.setattr(graft, "_gather_evidence", lambda text: [])

    async def naked(system, user):
        return "# Skill: check-names (GRAFT DRAFT)\n\nCheck names.\n"
    monkeypatch.setattr(graft, "_draft", naked)
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    client = app.test_client()
    client.token, client.root = app.config["APPROVAL_TOKEN"], tmp_path
    return client


def _open(client, fn, viewport=(1280, 900), init="", moments=None, token=True):
    """The page's writes reach the real routes, carrying the page's own token."""
    pool = ThreadPoolExecutor(1)      # as in life: a request thread, where no event loop runs

    def write(page):
        def relay(route):
            r = route.request
            if r.method != "POST":
                return route.fallback()
            res = pool.submit(client.post, r.url.split("body.test", 1)[1], data=r.post_data or "{}", headers={
                "Content-Type": "application/json",
                "X-Aedelgard-Approval-Token": r.headers.get("x-aedelgard-approval-token", "")}).result()
            route.fulfill(status=res.status_code, content_type="application/json", body=res.get_data(as_text=True))
        page.route("**/api/scars/*", relay)

    def wrapped(page):
        write(page)
        page.wait_for_selector("#sigLead[data-state]")
        return fn(page)
    get = lambda path: lambda args: client.get(path).get_json()  # noqa: E731
    return open_page("chat.html", "/", wrapped, viewport=viewport, init_script=INIT + init,
                     ctx={"body_version": "t", "shell_version": "", "approval_token": client.token if token else "",
                          "signal_scripts": ["signal-bar.js", "signal-scar-moments.js", "signal-scar-review.js", "signal-scars.js"]},
                     api={"/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
                          "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
                          "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
                          "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
                          "/api/cascade/summary": {"counts": {}}, "/api/next-ui/live": {"triad": {}},
                          "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
                          "/api/scars": get("/api/scars"), "/api/scars/ladder": get("/api/scars/ladder"),
                          "/api/scars/review": get("/api/scars/review"),
                          "/api/scars/moments": (lambda args: moments) if moments is not None else get("/api/scars/moments")})


def _start(page):
    page.wait_for_selector("#scrDrop:not([hidden]) .scr-go").click()
    page.wait_for_selector("#scars .sc-review .sc-step")


def _kept(client):
    path = client.root / "memory" / "scar_reviews.json"
    return {k: v["decision"] for k, v in json.loads(path.read_text(encoding="utf-8")).items()} if path.exists() else {}


# ── the drop-down ────────────────────────────────────────────────────


def test_the_drop_down_says_how_many_wait_and_later_leaves_a_chip(body):
    def fn(page):
        drop = page.wait_for_selector("#scrDrop:not([hidden])")
        page.wait_for_timeout(400)
        page.evaluate("document.querySelector('.keybar').style.paddingBottom = '40px'")     # the row grows after it dropped
        page.wait_for_function("document.getElementById('scrDrop').getBoundingClientRect().top >="
                               " document.querySelector('.keybar').getBoundingClientRect().bottom")
        said, focus = drop.inner_text(), page.evaluate("document.activeElement.closest('#scrDrop') !== null")
        html = drop.inner_html()
        page.locator("#scrDrop .scr-later").click()
        gone = page.locator("#scrDrop").is_hidden()
        chip = page.locator("#sigScars").inner_text()
        page.reload()
        page.wait_for_selector("#sigScars:not([hidden])")
        page.wait_for_timeout(300)
        again = page.locator("#scrDrop").is_visible()
        page.locator("#sigScars").click()
        return said, focus, html, gone, chip, again, page.locator("#scrDrop").is_visible()
    (said, focus, html, gone, chip, again, reopened), errors, _ = _open(body, fn)
    assert errors == []
    assert "You have 2 scars waiting to be reviewed" in said and "S003" in said and "S007" in said
    assert focus is False, "a notice must not take the keyboard from the person"
    assert "<b>release</b>" not in html
    assert gone and "2" in chip and not again and reopened


def test_nothing_waiting_shows_nothing(body):
    for s in scars.list_scars():
        body.post("/api/scars/review", json={"id": s["id"], "decision": "keep", "text": s["text"]},
                  headers={"X-Aedelgard-Approval-Token": body.token})

    def fn(page):
        page.wait_for_timeout(500)
        return page.locator("#sigScars").is_visible(), page.locator("#scrDrop").is_visible()
    shown, errors, _ = _open(body, fn)
    assert errors == [] and shown == (False, False)


def test_escape_closes_the_drop_down_and_it_fits_a_phone(body):
    def fn(page):
        page.wait_for_selector("#scrDrop:not([hidden])")
        box = page.locator("#scrDrop").bounding_box()
        fits = page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
        page.keyboard.press("Escape")
        return fits, box["x"] >= 0 and box["x"] + box["width"] <= 390, page.locator("#scrDrop").is_hidden()
    out, errors, _ = _open(body, fn, viewport=(390, 844))
    assert errors == [] and out == (True, True, True)


# ── the review ───────────────────────────────────────────────────────


def test_a_scar_is_followed_all_the_way_to_a_new_skill(body):
    def fn(page):
        _start(page)
        page.wait_for_selector(".sc-step[data-key='S003']")
        first = page.locator(".sc-review").inner_text()
        page.locator(".sc-step [data-do='keep']").click()
        page.wait_for_selector(".sc-step[data-key='S007']")
        draft = page.locator(".sc-step [data-do='draft']")
        draft.click()
        asks_twice = draft.inner_text()
        draft.click()
        page.wait_for_selector(".sc-step[data-kind='draft'] .sc-draft")
        shown = page.locator(".sc-step").inner_text()
        page.locator(".sc-step .sc-bless").click()
        page.locator(".sc-step .sc-bless").click()
        page.wait_for_selector(".sc-review[data-done]")
        page.wait_for_selector("#sigScars", state="hidden")
        return first, asks_twice, shown, page.locator(".sc-review").inner_text()
    (first, asks_twice, shown, done), errors, _ = _open(body, fn)
    assert errors == []
    assert "1 of 2" in first.lower() and "You have not judged this scar yet" in first and "Suggested" in first
    assert asks_twice.startswith("Confirm") and "Read the draft" in shown
    assert "Nothing waits on you" in done
    assert _kept(body) == {"S003": "keep", "S007": "skill"}
    assert [p.name.startswith("DRAFT_") for p in (body.root / "skills").glob("*.md")] == [False]


def test_a_request_to_the_mind_joins_the_chat_box_and_the_review_goes_on(body):
    (body.root / "memory" / "scar_corrections.json").write_text(json.dumps(
        {"as_of": "2026-12-25", "scars": {"S007": {"before": 3, "after": 2}}}), encoding="utf-8")

    def fn(page):
        page.evaluate("document.getElementById('input').value = 'half a thought'")
        _start(page)
        page.wait_for_selector(".sc-step[data-key='S007'][data-kind='returning']")
        suggested = page.locator(".sc-step .sc-btn.primary").get_attribute("data-do")
        page.locator(".sc-step [data-do='check']").click()
        page.wait_for_selector(".sc-step[data-key='S003']")
        page.locator(".sc-step [data-do='sharpen']").click()
        page.wait_for_selector(".sc-review[data-done]")
        held = page.locator("#input").input_value()
        page.locator(".sc-review .sc-tochat").click()
        return suggested, held, page.evaluate("document.getElementById('mayaWorkspaceCanvas').hidden")
    (suggested, held, in_chat), errors, _ = _open(body, fn)
    assert errors == [] and suggested == "check"
    assert held.startswith("half a thought\n") and "S007" in held and "S003" in held and in_chat
    assert len(scars.list_scars()) == 2, "a request to the mind changes no scar"


def test_a_refused_verdict_is_said_and_nothing_moves_on(body):
    def fn(page):
        _start(page)
        page.locator(".sc-step [data-do='keep']").click()
        page.wait_for_function("document.querySelector('.sc-step .sc-note').textContent")
        return page.locator(".sc-step .sc-note").inner_text(), page.locator(".sc-step").get_attribute("data-key")
    (note, key), errors, _ = _open(body, fn, token=False)
    assert "interactive Tower session" in note and "Reload this page" in note and key == "S003"
    assert _kept(body) == {}


def test_skipping_judges_nothing_and_a_link_opens_its_own_scar(body):
    def fn(page):
        _start(page)
        page.locator(".sc-review .sc-next").click()
        skipped = page.wait_for_selector(".sc-step[data-key='S007']").get_attribute("data-key")
        page.evaluate("location.hash = '#scar=S003'")
        page.wait_for_selector(".sc-step[data-key='S003']")
        return skipped
    skipped, errors, _ = _open(body, fn)
    assert errors == [] and skipped == "S007" and _kept(body) == {}


def test_previous_next_and_the_ids_go_to_any_waiting_scar(body):
    def fn(page):
        _start(page)
        page.locator(".sc-review .sc-prev").click()
        back = page.wait_for_selector(".sc-step[data-key='S007']").get_attribute("data-key")
        page.locator(".sc-review .sc-jump[data-key='S003']").click()
        page.wait_for_selector(".sc-step[data-key='S003']")
        current = page.locator(".sc-review .sc-jump[aria-current]").get_attribute("data-key")
        page.locator(".sc-review .sc-next").click()
        page.wait_for_selector(".sc-step[data-key='S007']")
        return back, current, page.locator(".sc-review .sc-eyebrow").inner_text()
    (back, current, eye), errors, _ = _open(body, fn)
    assert errors == [] and back == "S007" and current == "S003" and "2 of 2" in eye.lower()
    assert _kept(body) == {}, "moving through the review judges nothing"


def test_retire_asks_twice_then_retires_the_scar_as_the_persons_hand(body):
    def fn(page):
        _start(page)
        row = page.locator(".sc-scar[data-scar='S003']")
        retire = row.locator("[data-do='retire']")
        retire.click()
        asked = retire.inner_text()
        still = len(scars.list_scars())
        retire.click()
        page.wait_for_selector(".sc-scar[data-scar='S003']", state="detached")
        return asked, still, page.locator("#scNote").inner_text(), page.locator("#input").input_value()
    (asked, still, said, held), errors, _ = _open(body, fn)
    assert errors == [] and asked.startswith("Confirm") and still == 2
    assert [s["id"] for s in scars.list_scars()] == ["S007"] and "Retired S003" in said and held == ""
    log = "".join(p.read_text(encoding="utf-8") for p in (body.root / "memory").glob("2*.md"))
    assert "SCAR RETIRED [S003]" in log and "by the human" in log


def test_every_standing_scar_can_be_drafted_and_blessed_where_it_stands(body):
    def fn(page):
        _start(page)
        row = page.locator(".sc-scar[data-scar='S007']")
        choices = [b.get_attribute("data-do") for b in row.locator("[data-do]").all()]
        row.locator("[data-do='draft']").click()
        row.locator("[data-do='draft']").click()
        page.wait_for_selector(".sc-scar[data-scar='S007'] .sc-bless")
        bless = page.locator(".sc-scar[data-scar='S007'] .sc-bless")
        bless.click()
        bless.click()
        page.wait_for_selector(".sc-scar[data-scar='S007'] .sc-chip.ok")
        return choices, page.locator(".sc-scar[data-scar='S007']").inner_text()
    (choices, row), errors, _ = _open(body, fn)
    assert errors == [] and choices == ["draft", "check", "sharpen", "retire"]
    assert "blessed" in row and "Bless" not in row and len(scars.list_scars()) == 2


def test_the_review_fits_a_phone(body):
    def fn(page):
        _start(page)
        return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    fits, errors, _ = _open(body, fn, viewport=(390, 844))
    assert errors == [] and fits


# ── life-cycle events in the turn ────────────────────────────────────


def _event(body, before, after):
    feed = {"scars": before, "scars_ok": True, "fires": []}

    def fn(page):
        page.wait_for_function("localStorage.getItem('ae.scarMoments.seen')")
        page.evaluate("(() => { const b = document.createElement('div'); b.className = 'msg assistant';"
                      " const s = document.createElement('div'); s.className = 'steps'; b.appendChild(s);"
                      " document.getElementById('thread').appendChild(b); })()")
        feed["scars"] = after
        page.evaluate("window.dispatchEvent(new CustomEvent('ae:tool',{detail:{type:'tool_done'}}))")
        card = page.wait_for_selector("#thread .steps .scm-mem")
        return card.get_attribute("data-event"), card.inner_text(), page.locator("#scmToast").count()
    out, errors, _ = _open(body, fn, moments=feed)
    assert errors == []
    return out


def test_an_amended_scar_is_not_announced_as_a_new_one(body):
    event, said, toasts = _event(body, [S003], [dict(S003, text="Before a release -> run the whole gate.")])
    assert event == "amended" and "SCAR AMENDED" in said.upper() and "EARNED ·" not in said.upper() and toasts == 0
    assert "run the whole gate" in said and "Before a release -> run the gate." in said


def test_a_retired_scar_says_goodbye(body):
    event, said, toasts = _event(body, [S003], [])
    assert event == "retired" and "SCAR RETIRED" in said.upper() and "run the gate" in said and toasts == 0


def test_a_drafted_skill_is_announced(body):
    event, said, _ = _event(body, [S003], [dict(S003, draft="DRAFT_before-a-release")])
    assert event == "drafted" and "SKILL DRAFTED" in said.upper() and "S003" in said
