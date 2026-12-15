"""SCAR MOMENTS in the chat (tower/static/signal-scar-moments.js).

A scar's check firing on a command joins the turn as a red-tinted remembrance;
a scar the page has not seen rises as a "scar earned" moment whose link opens
Knowledge > Scars & Grafts on it. A first visit greets nothing, and motion stops
under reduced motion. The scars door is fed by a real Tower; the moments feed
is invented here so each test controls what happened."""
from __future__ import annotations

import json

import pytest

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page
from harness import graft, scars

LINES = ("- [S003 | promoted 2026-09-02 | corridor: release] Before a <b>release</b> -> run the gate.\n"
         "- [S007 | promoted 2026-12-15 | corridor: scars in chat] Before git push -> check for private names.\n")
INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")
S003 = {"id": "S003", "date": "2026-09-02", "corridor": "release", "text": "Before a <b>release</b> -> run the gate.", "draft": None}
FIRE = {"ts": "2026-12-15T17:00:01+00:00", "scar_id": "S003", "name": "gate", "reason": "exit 1",
        "command": "git push origin main", "denied": True, "would_deny": False}


@pytest.fixture
def client(tmp_path, monkeypatch):
    cfg, mem, sk = tmp_path / "config", tmp_path / "memory", tmp_path / "skills"
    for d in (cfg, mem, sk):
        d.mkdir()
    (cfg / "SCARS.md").write_text(f"# SCARS\n\n{scars.BEGIN}\n{LINES}{scars.END}\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_SCARS_FILE", str(cfg / "SCARS.md"))
    monkeypatch.setenv("AEDELGARD_MEMORY_DIR", str(mem))
    monkeypatch.setenv("AEDELGARD_SKILLS_DIR", str(sk))
    monkeypatch.setenv("MEMPALACE_PATH", str(tmp_path / "no-palace"))
    monkeypatch.setattr(graft, "_gather_evidence", lambda text: [])
    assert "Grafted S007" in graft.graft("S007", _draft_fn=lambda s, u: "# Skill: check-names\n\nCheck names.\n")
    from tower.app import create_tower
    return create_tower(agent=None, scheduler=None).test_client()


def _open(client, fn, feed, viewport=(1280, 900), reduced=False, seen=None):
    api = {
        "/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}}, "/api/next-ui/live": {"your_mind": {"cards": []}, "triad": {"skills": []}},
        "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
        "/api/scars": lambda args: client.get("/api/scars").get_json(),
        "/api/scars/ladder": lambda args: client.get("/api/scars/ladder").get_json(),
        "/api/scars/moments": lambda args: dict(feed, now="2026-12-15T17:00:00+00:00"),
    }
    init = INIT + ("localStorage.removeItem('ae.scarMoments.seen');" if seen is None
                   else "localStorage.setItem('ae.scarMoments.seen'," + json.dumps(json.dumps(seen)) + ");")

    def wrapped(page):
        if reduced:
            page.emulate_media(reduced_motion="reduce")

        page.wait_for_selector("#sigLead[data-state]")
        page.wait_for_function("window.AeScarMoments")
        return fn(page)
    return open_page("chat.html", "/", wrapped,
                     ctx={"body_version": "t", "shell_version": "", "signal_scripts": ["signal-bar.js", "signal-scar-moments.js", "signal-scars.js"]},
                     api=api, viewport=viewport, init_script=init)


def _live_turn(page):
    """A turn in flight, as chat.html builds one: a reply bubble holding its steps."""
    page.evaluate("(() => { const b = document.createElement('div'); b.className = 'msg assistant';"
                  " const s = document.createElement('div'); s.className = 'steps'; b.appendChild(s);"
                  " document.getElementById('thread').appendChild(b); })()")


def _tool_done(page):
    page.evaluate("window.dispatchEvent(new CustomEvent('ae:tool',{detail:{type:'tool_done',name:'run_shell',result:'ok'}}))")


def test_a_first_visit_greets_no_scar_it_already_has(client):
    feed = {"scars": [S003, dict(S003, id="S007", text="Before git push -> check for private names.")], "fires": []}

    def fn(page):
        page.wait_for_function("localStorage.getItem('ae.scarMoments.seen')")
        _tool_done(page)
        page.wait_for_timeout(900)
        return page.locator("#scmToast").count(), page.locator(".scm-mem").count()
    (toasts, cards), errors, _ = _open(client, fn, feed)
    assert errors == [] and toasts == 0 and cards == 0


def test_a_feed_that_answers_nothing_seeds_nothing(client):
    """An older body answers {} here: that must not make every scar 'new' later."""
    feed = {}

    def fn(page):
        page.wait_for_timeout(600)
        feed.update(scars=[S003], fires=[])
        _tool_done(page)
        page.wait_for_timeout(900)
        return page.locator("#scmToast").count(), page.locator(".scm-mem").count()
    (toasts, cards), errors, _ = _open(client, fn, feed)
    assert errors == [] and toasts == 0 and cards == 0


def test_a_fired_scar_joins_the_turn_as_a_red_remembrance(client):
    feed = {"scars": [S003], "fires": []}

    def fn(page):
        page.wait_for_function("localStorage.getItem('ae.scarMoments.seen')")
        feed["fires"] = [FIRE]
        _live_turn(page)
        _tool_done(page)
        card = page.wait_for_selector("#thread .steps .scm-mem[data-scar='S003']")
        _tool_done(page)                                   # asked again, it is not drawn twice
        page.wait_for_timeout(900)
        return (card.inner_text(), card.inner_html(), page.locator(".scm-mem").count(),
                card.evaluate("e => getComputedStyle(e).borderTopColor"))
    (text, html, count, border), errors, _ = _open(client, fn, feed)
    assert errors == [] and count == 1
    assert "REMEMBERED" in text.upper() and "S003" in text and "stopped this command before it ran" in text
    assert "git push origin main" in text
    assert "&lt;b&gt;release&lt;/b&gt;" in html and "<b>release</b>" not in html
    assert border.startswith("rgba(217, 138, 138")       # the livery's --bad, not amber


def test_a_new_scar_rises_as_a_moment_and_its_link_opens_it_to_be_judged(client):
    s007 = {"id": "S007", "date": "2026-12-15", "corridor": "scars in chat",
            "text": "Before git push -> check for private names.", "draft": "DRAFT_before-git-push-check-for-private-names"}
    feed = {"scars": [S003], "fires": []}

    def fn(page):
        page.wait_for_function("localStorage.getItem('ae.scarMoments.seen')")
        feed["scars"] = [S003, s007]                        # the mind promotes it during the turn
        _live_turn(page)
        _tool_done(page)
        toast = page.wait_for_selector("#scmToast[data-scar='S007']")
        said = toast.inner_text()
        in_turn = page.locator("#thread .steps .scm-mem.earned[data-scar='S007']").count()
        page.locator("#scmToast .scm-go").click()
        page.wait_for_selector("#scars .scm-focus")
        return (said, in_turn, page.evaluate("location.hash"),
                page.evaluate("[...document.querySelectorAll('#scars .scm-focus')].map(e => e.dataset.scar || e.dataset.slug)"),
                page.evaluate("JSON.parse(localStorage.getItem('ae.scarMoments.seen'))"))
    (said, in_turn, hash_, focused, seen), errors, _ = _open(client, fn, feed)
    assert errors == []
    assert "NEW SCAR EARNED" in said.upper() and "S007 is waiting to be judged" in said and "Judge it here" in said
    assert in_turn == 1
    assert hash_ == "#scar=S007"
    assert set(focused) == {"S007", s007["draft"]}
    assert "S007|" + s007["text"] in seen


def test_a_link_to_a_scar_opens_it_on_load(client):
    feed = {"scars": [S003], "fires": []}

    def fn(page):
        page.evaluate("location.hash = '#scar=S003'")
        page.wait_for_selector("#scars .sc-scar[data-scar='S003'].scm-focus")
        return True
    ok, errors, _ = _open(client, fn, feed)
    assert errors == [] and ok


def test_reduced_motion_stills_the_moment(client):
    s007 = dict(S003, id="S007", text="Before git push -> check for private names.")
    feed = {"scars": [S003, s007], "fires": []}

    def fn(page):
        _tool_done(page)
        toast = page.wait_for_selector("#scmToast")
        return toast.evaluate("e => getComputedStyle(e).animationName")
    anim, errors, _ = _open(client, fn, feed, reduced=True, seen=["S003|" + S003["text"]])
    assert errors == [] and anim == "none"


def test_the_moment_fits_a_phone(client):
    s007 = dict(S003, id="S007", text="Before git push -> check for private names.")
    feed = {"scars": [S003, s007], "fires": []}

    def fn(page):
        _tool_done(page)
        page.wait_for_selector("#scmToast")
        return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    fits, errors, _ = _open(client, fn, feed, viewport=(390, 844), seen=["S003|" + S003["text"]])
    assert errors == [] and fits


def test_transient_scars_read_error_does_not_wipe_seen_or_retoast(client):
    """A transient list_scars() failure (scars_ok=False) must not prune localStorage
    or re-greet standing scars as 'new' once the read recovers."""
    feed = {"scars": [S003], "scars_ok": True, "fires": []}

    def fn(page):
        page.wait_for_function("localStorage.getItem('ae.scarMoments.seen')")
        feed.update(scars=[], scars_ok=False)
        _tool_done(page)
        page.wait_for_timeout(900)
        seen_during_error = page.evaluate("JSON.parse(localStorage.getItem('ae.scarMoments.seen'))")
        feed.update(scars=[S003], scars_ok=True)
        _tool_done(page)
        page.wait_for_timeout(900)
        return seen_during_error, page.locator("#scmToast").count(), page.locator(".scm-mem").count()
    (seen_during_error, toasts, cards), errors, _ = _open(client, fn, feed)
    assert errors == []
    assert "S003|" + S003["text"] in seen_during_error
    assert toasts == 0 and cards == 0


def test_opening_a_second_scar_clears_focus_from_the_first(client):
    s007 = {"id": "S007", "date": "2026-12-15", "corridor": "scars in chat",
            "text": "Before git push -> check for private names.",
            "draft": "DRAFT_before-git-push-check-for-private-names"}
    feed = {"scars": [S003, s007], "scars_ok": True, "fires": []}

    def fn(page):
        page.evaluate("location.hash = '#scar=S003'")
        page.wait_for_selector("#scars .sc-scar[data-scar='S003'].scm-focus")
        page.evaluate("location.hash = '#scar=S007'")
        page.wait_for_selector("#scars .sc-scar[data-scar='S007'].scm-focus")
        return page.evaluate("[...document.querySelectorAll('#scars .scm-focus')].map(e => e.dataset.scar || e.dataset.slug)")
    focused, errors, _ = _open(client, fn, feed)
    assert errors == []
    assert "S003" not in focused
    assert "S007" in focused

