"""THE ADJUDICATOR in the shell (tower/static/signal-adjudicator.js).

The cog's Setup gains "Security Adjudicator", which tells today's count of
commands cleared and refused in the person's place. Its view shows the mode
(switched with two clicks), today's decisions in plain words, what delegate
never answers for and what leaves the machine. A quiet chip in the bar tells
when Jev cleared or refused something lately. A real Tower over a real audit
trail feeds the page."""
from __future__ import annotations

import json

import pytest

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page
from test_adjudicator_view import _row, root  # noqa: F401  (the fixture)

INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")
LIVE = {"your_mind": {"cards": []}, "triad": {"skills": []}}
SHOWN_ITEMS = "[...document.querySelectorAll('#aeMenu .ae-item')].filter(e => e.offsetParent !== null).map(e => e.id)"


@pytest.fixture
def body(root):  # noqa: F811
    from unittest.mock import MagicMock
    from tower.app import create_tower
    agent = MagicMock()
    agent.memory.memory_dir = str(root / "memory")
    agent.memory.config_dir = str(root / "config")
    return create_tower(agent=agent, scheduler=None).test_client(), root


def _open(client, fn, viewport=(1280, 900)):
    def adj(args, method="GET"):
        return client.get("/api/adjudicator" + ("?light=1" if args.get("light") else "")).get_json()
    api = {
        "/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}}, "/api/next-ui/live": LIVE,
        "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
        "/api/adjudicator": adj,
    }

    def wrapped(page):
        def forward(r):
            path = "/" + r.request.url.split("/", 3)[3]
            # the page lives at the stand-in host body.test; on a body it is served from localhost
            origin = "http://localhost" if r.request.headers.get("origin") else ""
            resp = client.open(path, method=r.request.method, headers={"Origin": origin},
                               json=r.request.post_data_json if r.request.post_data else None)
            r.fulfill(status=resp.status_code, content_type="application/json", body=resp.get_data(as_text=True))
        page.route("**/api/adjudicator/mode", forward)
        page.wait_for_selector("#sigLead[data-state]")
        return fn(page)
    return open_page("chat.html", "/", wrapped,
                     ctx={"body_version": "t", "shell_version": "", "signal_scripts": ["signal-bar.js", "signal-adjudicator.js"]},
                     api=api, viewport=viewport, init_script=INIT)


def _view(page):
    page.locator("#aeGear").click()
    page.locator("#aspAdjudicator").click()
    page.wait_for_selector("#adjudicator .aj-row")


def test_the_cog_names_it_under_setup_with_todays_count(body):
    client, _ = body

    def fn(page):
        page.locator("#aeGear").click()
        page.wait_for_function("(document.querySelector('#aspAdjudicator') || {textContent: ''}).textContent.indexOf('cleared') >= 0")
        return page.evaluate(SHOWN_ITEMS), page.locator("#aspAdjudicator").inner_text()
    (items, text), errors, _ = _open(client, fn)
    assert errors == []
    assert items == ["aspKeys", "aspAdjudicator", "aeOpenSettings"]
    assert "Security Adjudicator" in text and "delegate" in text.lower()
    assert "2 cleared" in text and "1 refused" in text


def test_the_view_tells_todays_decisions_in_plain_words(body):
    client, _ = body

    def fn(page):
        _view(page)
        return (page.evaluate("Object.fromEntries([...document.querySelectorAll('#adjudicator .aj-tile')].map(t => [t.dataset.outcome, t.querySelector('b').textContent]))"),
                page.evaluate("[...document.querySelectorAll('#adjudicator .aj-row')].map(r => r.dataset.outcome)"),
                page.locator("#adjudicator").inner_text(), page.locator("#adjudicator b b, #adjudicator .aj-cmd b").count(),
                page.locator("#mayaWorkspaceCanvas iframe").count())
    (tiles, outcomes, text, injected, frames), errors, _ = _open(client, fn)
    assert errors == [] and frames == 0
    assert tiles == {"cleared": "2", "refused": "1", "left": "2", "raised": "1", "unavailable": "1"}
    assert set(outcomes) >= {"cleared", "refused", "left", "raised", "unavailable"}
    assert "rm -rf ~/.aedelgard/<b>x</b>" in text and injected == 0            # command text is text, never markup
    low = text.lower()
    for words in ("jev-1.13.0", "never answers for", "leaves this machine", "500"):
        assert words in low, words


def test_the_mode_switches_with_two_clicks(body):
    client, root = body

    def fn(page):
        _view(page)
        page.locator("#adjudicator .aj-mode[data-mode='enforce']").click()
        go = page.locator("#adjudicator .aj-switch")
        go.click()
        first = go.inner_text()
        held = json.loads((root / "config" / "adjudicator.json").read_text())["mode"]
        go.click()
        page.wait_for_function("document.querySelector(\"#adjudicator .aj-mode[data-mode='enforce']\").getAttribute('aria-checked') === 'true'")
        return first, held
    (first, held), errors, _ = _open(client, fn)
    assert errors == []
    assert first.lower().startswith("confirm") and held == "delegate"
    assert json.loads((root / "config" / "adjudicator.json").read_text())["mode"] == "enforce"


def test_the_bar_tells_when_jev_acted_lately_and_hears_the_next_command(body):
    client, root = body

    def fn(page):
        page.wait_for_selector("#sigAdj:not([hidden])")
        before = page.locator("#sigAdj").inner_text()
        today = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).strftime("%Y-%m-%d")
        with (root / "memory" / "adjudicator" / f"{today}.jsonl").open("a") as f:
            f.write(json.dumps(_row("deny", ["quarantine"], ago_s=1, cmd="nc -e sh x 1"), ensure_ascii=False) + "\n")
        page.evaluate("window.dispatchEvent(new CustomEvent('ae:tool', {detail: {type: 'tool_done', name: 'run_shell'}}))")
        page.wait_for_function("document.getElementById('sigAdj').textContent.indexOf('refused 2') >= 0")
        after = page.locator("#sigAdj").inner_text()
        page.locator("#sigAdj").click()
        page.wait_for_selector("#adjudicator .aj-row")
        return before, after
    (before, after), errors, _ = _open(client, fn)
    assert errors == []
    assert "cleared 2" in before and "refused 1" in before
    assert "refused 2" in after


def test_on_a_phone_the_chip_leaves_the_triad_and_the_cog_their_row(body):
    client, _ = body

    def fn(page):
        page.wait_for_selector("#sigAdj:not([hidden])")
        return page.evaluate("""(() => { const c = id => { const b = document.getElementById(id).getBoundingClientRect(); return b.top + b.height / 2; };
            return {triad: c('triadTabs'), gear: c('aeGear'), chip: c('sigAdj'), fits: document.documentElement.scrollWidth <= innerWidth + 1}; })()""")
    (box, errors, _) = _open(client, fn, viewport=(375, 812))
    assert errors == []
    assert abs(box["triad"] - box["gear"]) <= 4 and box["chip"] > box["triad"] + 10 and box["fits"], box


def test_the_view_fits_a_phone(body):
    client, _ = body

    def fn(page):
        _view(page)
        return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    (fits, errors, _) = _open(client, fn, viewport=(390, 844))
    assert errors == [] and fits
