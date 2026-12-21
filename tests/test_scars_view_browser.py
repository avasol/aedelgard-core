"""SCARS, in the shell (tower/static/signal-scars.js).

Knowledge > Scars & Grafts draws the scars natively: the cap, the ladder, the
drafts awaiting a blessing (Bless and Dismiss ask twice) and the standing scars.
A count of drafts waiting rides the Knowledge tab and the Scars door, so a
blessing is never missed. A real Tower over real scar files feeds the page."""
from __future__ import annotations

import pytest

from _fidelity import DRONE, LEVEL, MODEL, history
from _tower_page import open_page
from harness import graft, scars

LINES = ("- [S003 | promoted 2026-09-02 | corridor: release] Before a <b>release</b> -> run the gate. (3 incidents)\n"
         "- [S007 | promoted 2026-10-01] Before X -> check Y. (3 incidents)\n")
INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")
LIVE = {"triad": {}}


@pytest.fixture
def body(tmp_path, monkeypatch):
    cfg, mem, sk = tmp_path / "config", tmp_path / "memory", tmp_path / "skills"
    for d in (cfg, mem, sk):
        d.mkdir()
    (cfg / "SCARS.md").write_text(f"# SCARS\n\n{scars.BEGIN}\n{LINES}{scars.END}\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_SCARS_FILE", str(cfg / "SCARS.md"))
    monkeypatch.setenv("AEDELGARD_MEMORY_DIR", str(mem))
    monkeypatch.setenv("AEDELGARD_SKILLS_DIR", str(sk))
    monkeypatch.setenv("MEMPALACE_PATH", str(tmp_path / "no-palace"))
    monkeypatch.setattr(graft, "_gather_evidence", lambda text: [])
    assert "Grafted S007" in graft.graft("S007", _draft_fn=lambda s, u: "# Skill: check-y\n\nDo Y before X.\n")
    from tower.app import create_tower
    return create_tower(agent=None, scheduler=None).test_client(), tmp_path


def _open(client, fn, viewport=(1280, 900)):
    api = {
        "/api/history": {"history": history()}, "/api/model": MODEL, "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}}, "/api/next-ui/live": LIVE,
        "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
        "/api/scars": lambda args, method="GET": client.get("/api/scars").get_json(),
    }

    def wrapped(page):
        def forward(r):
            path = "/" + r.request.url.split("/", 3)[3]
            resp = client.open(path, method=r.request.method,
                               json=r.request.post_data_json if r.request.post_data else None)
            r.fulfill(status=resp.status_code, content_type="application/json", body=resp.get_data(as_text=True))
        page.route("**/api/scars**", forward)
        page.wait_for_selector("#sigLead[data-state]")
        return fn(page)
    return open_page("chat.html", "/", wrapped,
                     ctx={"body_version": "t", "shell_version": "", "signal_scripts": ["signal-bar.js", "signal-scars.js"]},
                     api=api, viewport=viewport, init_script=INIT)


def _scars_door(page):
    page.locator("#triadTabs [data-pillar='knowledge']").click()
    page.evaluate("document.querySelector(\"#mayaSidebar [data-door='scars']\").click()")   # on a phone the rail is a drawer
    page.wait_for_selector("#scars .sc-scar")


def test_a_waiting_blessing_is_counted_on_the_knowledge_tab_and_the_scars_door(body):
    client, _ = body

    def fn(page):
        page.wait_for_selector("#triadTabs [data-pillar='knowledge'] .sc-badge")
        return (page.locator("#triadTabs [data-pillar='knowledge'] .sc-badge").inner_text(),
                page.locator("#mayaSidebar [data-door='scars'] .sc-badge").inner_text())
    (tab, door), errors, _ = _open(client, fn)
    assert errors == [] and tab == "1" and door == "1"


def test_the_scars_door_is_drawn_in_the_shell_with_cap_ladder_and_scars(body):
    client, _ = body

    def fn(page):
        _scars_door(page)
        return (page.locator("#mayaWorkspaceCanvas iframe").count(),
                page.locator("#scars .sc-cap i.on").count(), page.locator("#scars .sc-cap i").count(),
                page.evaluate("[...document.querySelectorAll('#scars .sc-rung')].map(r => r.dataset.rung)"),
                page.evaluate("Object.fromEntries([...document.querySelectorAll('#scars .sc-scar')].map(s => [s.dataset.scar, s.dataset.at]))"),
                page.locator("#scars").inner_html())
    (frames, filled, slots, rungs, at, inner), errors, _ = _open(client, fn)
    assert errors == []
    assert frames == 0                                    # drawn natively, not the old page in a frame
    assert (filled, slots) == (2, 12)
    assert rungs == ["correction", "notice", "instruction", "skill", "guard"]
    assert at == {"S003": "instruction", "S007": "skill"}
    assert "&lt;b&gt;release&lt;/b&gt;" in inner and "<b>release</b>" not in inner


def test_bless_asks_twice_then_makes_the_draft_a_skill(body):
    client, root = body
    (draft,) = (root / "skills").glob("DRAFT_*.md")

    def fn(page):
        _scars_door(page)
        bless = page.locator("#scars .sc-draft .sc-bless")
        bless.click()
        first = bless.inner_text()
        held = draft.is_file()
        bless.click()
        page.wait_for_function("!document.querySelector('#scars .sc-draft')")
        page.wait_for_function("!document.querySelector('#triadTabs [data-pillar=knowledge] .sc-badge')")
        return first, held
    (first, held), errors, _ = _open(client, fn)
    assert errors == []
    assert first == "Confirm bless" and held
    assert not draft.exists() and (root / "skills" / draft.name[len("DRAFT_"):]).is_file()


def test_dismiss_asks_twice_and_keeps_a_trace(body):
    client, root = body
    (draft,) = (root / "skills").glob("DRAFT_*.md")

    def fn(page):
        _scars_door(page)
        dismiss = page.locator("#scars .sc-draft .sc-dismiss")
        dismiss.click()
        dismiss.click()
        page.wait_for_function("!document.querySelector('#scars .sc-draft')")
    (_, errors, _) = _open(client, fn)
    assert errors == []
    assert not draft.exists()
    assert list((root / "skills" / "_dismissed").glob("*" + draft.stem[len("DRAFT_"):] + "*"))


def test_ask_the_mind_about_a_scar_writes_into_the_chat_and_returns_to_it(body):
    client, _ = body

    def fn(page):
        _scars_door(page)
        page.locator("#scars .sc-scar[data-scar='S003'] .sc-ask").click()
        return (page.locator("#input").input_value(),
                page.evaluate("document.getElementById('mayaWorkspaceCanvas').hidden"))
    (said, back), errors, _ = _open(client, fn)
    assert errors == []
    assert "S003" in said and back is True


def test_scars_fit_a_phone(body):
    client, _ = body

    def fn(page):
        _scars_door(page)
        return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")
    (fits, errors, _) = _open(client, fn, viewport=(390, 844))
    assert errors == [] and fits


def test_each_scar_shows_its_evidence_and_the_ask_carries_it(body, monkeypatch):
    """EVIDENCE (harness/evidence.py): whether the person's corrections stopped
    after the scar stood, and that a scar with no check is not judged by silence."""
    import json
    client, root = body
    monkeypatch.setenv("AEDELGARD_DOTENV", str(root / ".env"))    # the Tower's data root is this body
    (root / "memory" / "scar_corrections.json").write_text(json.dumps({"as_of": "2026-12-20", "scars": {
        "S003": {"before": 3, "after": 0}, "S007": {"before": 3, "after": 2}}}), encoding="utf-8")

    def fn(page):
        _scars_door(page)
        lines = page.evaluate("Object.fromEntries([...document.querySelectorAll('#scars .sc-scar')].map("
                              "s => [s.dataset.scar, [s.querySelector('.sc-evidence').textContent,"
                              " [...s.querySelectorAll('.sc-verdict')].map(c => c.textContent)]]))")
        page.locator("#scars .sc-scar[data-scar='S007'] .sc-ask").click()
        return lines, page.locator("#input").input_value()
    (lines, said), errors, _ = _open(client, fn)
    assert errors == []
    assert lines["S003"][1] == ["holding"]
    assert lines["S003"][0].startswith("Holding: 3 corrections like it before it was promoted, none since.")
    assert lines["S007"][1] == ["mistake came back"]
    assert "came back: 2 corrections like it since it was promoted" in lines["S007"][0]
    assert all("No check is attached" in text for text, _ in lines.values())
    assert "The evidence: The mistake came back" in said
