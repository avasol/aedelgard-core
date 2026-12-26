"""THE WATCHED PULL REQUESTS over the conversation (tower/static/signal-prs.js).
The board is the body's own (harness/pr_life.py) on invented pull requests.
Set AE_SHOTS=<folder> to keep screenshots."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest

from _fidelity import DRONE, LEVEL, MODEL, STATUS
from _tower_page import open_page
from harness import github_wake as gw, pr_life

SCRIPTS = ["signal-bar.js", "signal-now.js", "signal-prs.js", "signal-pulse.js", "signal-rail.js"]
INIT = ("window.__es=[];window.EventSource=class{constructor(u){this.url=u;this.readyState=1;window.__es.push(this);}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")
SEND = """([url, snap]) => { for (const es of window.__es) if (es.url.indexOf(url) === 0 && es.onmessage)
    es.onmessage({data: JSON.stringify(snap)}); }"""


def _t(minutes_ago):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pull(n, title, opened, updated, sha="a1b2c3d4", **over):
    return {"number": n, "title": title, "html_url": f"https://github.com/octo/loom/pull/{n}", "state": "open",
            "user": {"login": "octo"}, "created_at": _t(opened), "updated_at": _t(updated), "head": {"sha": sha}, **over}


def _runs(names, began, done=None, bad=(), base=100):
    return [{"id": base + i, "name": n, "status": "completed" if done is not None else "in_progress",
             "conclusion": None if done is None else "failure" if n in bad else "success", "started_at": _t(began),
             "completed_at": None if done is None else _t(done), "check_suite": {"id": base},
             "html_url": f"https://github.com/octo/loom/runs/{base + i}"} for i, n in enumerate(names)]


CHECKS = ["lint", "types", "unit", "browser", "installer"]


def _review(rid, state, ago, by="mira"):
    return {"id": rid, "state": state, "user": {"login": by}, "submitted_at": _t(ago), "html_url": f"https://github.com/octo/loom/r/{rid}"}


@pytest.fixture
def board(tmp_path, monkeypatch):
    monkeypatch.delenv("AEDELGARD_GITHUB_WAKE", raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("GITHUB_TOKEN", "synthetic")
    gw.configure(tmp_path)
    gw.save_settings({"door": "poll", "cap_usd": 5})
    for n in (41, 42, 43):
        gw.watch(f"octo/loom#{n}")
    a, b, c = (f"octo/loom#{n}" for n in (41, 42, 43))
    title = "Teach the loom to count its own threads"
    pr_life.fold(a, pull=_pull(41, title, 190, 185), runs=_runs(CHECKS, 186), sha="a1b2c3d4", whole=True)
    pr_life.fold(a, sha="a1b2c3d4", runs=_runs(CHECKS, 186, 171, bad=["unit"]), whole=True)
    pr_life.fold(a, reviews=[_review(1, "CHANGES_REQUESTED", 150)])
    pr_life.fold(a, pull=_pull(41, title, 190, 95, sha="b2c3d4e5"), sha="b2c3d4e5", runs=_runs(CHECKS, 94, base=200), whole=True)
    pr_life.fold(a, sha="b2c3d4e5", runs=_runs(CHECKS, 94, 80, base=200), whole=True)
    pr_life.fold(a, reviews=[_review(2, "APPROVED", 32)])
    pr_life.fold(b, pull=_pull(42, "Quieter shuttle on long rows", 24, 22), sha="a1b2c3d4", runs=_runs(CHECKS, 21, base=300), whole=True)
    pr_life.fold(b, sha="a1b2c3d4", runs=_runs(CHECKS[:3], 21, 9, base=300))
    pr_life.fold(c, pull=_pull(43, "Mend the selvedge", 130, 118), sha="a1b2c3d4", runs=_runs(CHECKS, 128, 118, base=400), whole=True)
    pr_life.fold(c, pull=_pull(43, "Mend the selvedge", 130, 50, state="closed", merged_at=_t(50), merged_by={"login": "octo"}))
    yield tmp_path
    gw.configure(None)


def _hist():
    ts = _t(6)
    return [{"role": "user", "origin": "user", "text": "Check what the review on 41 asked for, then keep going.", "ts": ts, "id": "j1"},
            {"role": "assistant", "origin": "mind", "text": "On it.", "display_body": "On it.", "ts": ts, "id": "j2", "turn": "t-1", "status": STATUS}]


def _open(fn, viewport=(1360, 860)):
    api = {"/api/history": {"history": _hist()}, "/api/model": MODEL, "/api/drone": DRONE,
           "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []}, "/api/thinking/level": LEVEL, "/api/thinking": {"on": True},
           "/api/chat/active": {"alive": False}, "/api/approvals": {"pending": [], "closed": []}, "/api/cascade/summary": {"counts": {}},
           "/api/chat/send": {"turn_id": "t-9"}}

    def ready(page):
        page.wait_for_selector("#sigLead[data-state]")
        page.wait_for_selector("text=On it.")
        return fn(page)
    return open_page("chat.html", "/", ready, api=api, viewport=viewport, init_script=INIT,
                     ctx={"body_version": "t", "shell_version": "", "signal_scripts": SCRIPTS})


def _pulse(page):
    page.evaluate(SEND, ["/api/pulse/events", {"prs": pr_life.board()}])


def _turn(page):
    """A live turn with tool calls, so the strip is seen over them."""
    page.fill("#input", "Go on")
    page.click("#send")
    page.wait_for_function("window.__es.some(e => e.url.indexOf('/api/chat/events') === 0)")
    for name, arg, out in (("run_shell", "git log --oneline -5", "ok"), ("read_file", "loom/threads.py", "ok"),
                           ("grep", "count_threads", "12 matches"), ("run_shell", "python -m pytest tests/test_threads.py -q", "31 passed"),
                           ("edit_file", "loom/threads.py", "ok"), ("run_shell", "git push", None)):
        page.evaluate(SEND, ["/api/chat/events", {"type": "tool_start", "name": name, "input": arg}])
        if out:
            page.evaluate(SEND, ["/api/chat/events", {"type": "tool_done", "name": name, "result": out}])


def _shot(page, name):
    folder = os.environ.get("AE_SHOTS")
    if folder:
        page.wait_for_timeout(400)
        page.screenshot(path=os.path.join(folder, name + ".png"))


def test_the_strip_says_how_each_stands_and_opens_over_the_tool_calls(board):
    def fn(page):
        assert not page.locator("#aePrs").is_visible()              # nothing heard, nothing shown
        _pulse(page)
        _turn(page)
        segs = page.locator(".pr-seg").all_inner_texts()
        page.locator("#panelToggle").click(trial=True, timeout=3000)    # the Helm's button is not covered
        _shot(page, "strip")
        scroll = page.locator("#scroll").bounding_box()
        page.click(".pr-open")
        moved = page.locator("#scroll").bounding_box() != scroll
        _shot(page, "lifelines")
        rows = page.locator(".pr-row")
        marks = rows.nth(0).locator(".pr-mark")
        labels = [marks.nth(i).get_attribute("aria-label") for i in range(marks.count())]
        lefts = [marks.nth(i).bounding_box()["x"] for i in range(marks.count())]
        marks.nth(2).click()
        lit = rows.nth(0).locator("li[data-on]")
        lit_text, href = lit.inner_text(), lit.locator("a").get_attribute("href")
        _shot(page, "entries")
        foot = page.locator(".pr-foot").inner_text()
        page.keyboard.press("Escape")
        return segs, moved, labels, lefts, lit_text, href, foot, page.locator(".pr-panel").is_visible()
    (segs, moved, labels, lefts, lit, href, foot, still), errors, _ = _open(fn)
    assert errors == []
    say = [" ".join(s.split()) for s in segs]
    assert say[0] == "loom #41 all 5 checks passed, approved" and say[1] == "loom #42 3 of 5 checks passed"
    assert say[2].startswith("loom #43 merged ")
    assert not moved                                                # it lies over the conversation, never shifts it
    assert [x.split("  ")[1] for x in labels] == ["opened by octo", "checks started", "unit failed", "mira asked for changes",
                                                  "new commit b2c3d4e", "checks started", "5 checks passed", "mira approved"]
    assert lefts == sorted(lefts) and all(b - a > 12 for a, b in zip(lefts, lefts[1:]))
    assert "unit failed" in lit and href == "https://github.com/octo/loom/runs/102"
    assert "No model is asked" in foot and "Every seal holds" in foot
    assert not still


def test_news_is_said_once_then_the_strip_returns(board):
    def fn(page):
        page.clock.install()
        _pulse(page)
        quiet = page.locator(".pr-news").is_visible()               # what was there at first is not news
        pr_life.fold("octo/loom#42", sha="a1b2c3d4", runs=_runs(CHECKS, 21, 0, base=300), whole=True)
        _pulse(page)
        news = page.locator(".pr-news").inner_text()
        _turn(page)
        _shot(page, "news")
        page.clock.run_for(13000)
        return quiet, news, page.locator(".pr-news").is_visible(), page.locator(".pr-seg").nth(1).inner_text()
    (quiet, news, after, seg), errors, _ = _open(fn)
    assert errors == []
    assert not quiet and news == "loom #42: 5 checks passed" and not after
    assert "all 5 checks passed" in seg


def test_a_broken_seal_and_a_silent_github_are_said_out_loud(board):
    path = pr_life._path("octo/loom#41")
    path.write_text(path.read_text(encoding="utf-8").replace('"check failed"', '"checks passed"'), encoding="utf-8")
    pr_life._say_error("octo/loom#42", "GitHub answered 502")

    def fn(page):
        _pulse(page)
        page.click(".pr-open")
        _shot(page, "broken-seal")
        return page.locator(".pr-warn").all_inner_texts(), page.locator(".pr-foot").inner_text()
    (warn, foot), errors, _ = _open(fn)
    assert errors == []
    assert warn[0].startswith("Entry 3 of this record was changed") and warn[1].startswith("GitHub answered 502. This is how it stood at")
    assert "seal" not in foot


def test_a_title_from_github_is_text_and_a_phone_fits(board):
    pr_life.fold("octo/loom#42", pull=_pull(42, "<img src=x onerror=window.__pwned=1>", 24, 1))

    def fn(page):
        _pulse(page)
        page.click(".pr-open")
        _shot(page, "phone")
        return page.evaluate("[window.__pwned, document.querySelectorAll('#aePrs img').length, "
                             "document.querySelector('.pr-panel').scrollWidth - document.querySelector('.pr-panel').clientWidth]")
    (pwned, images, over), errors, _ = _open(fn, viewport=(390, 844))
    assert errors == [] and pwned is None and images == 0 and over <= 0


def test_a_finished_pr_leaves_the_strip_on_its_own(board, monkeypatch):
    def fn(page):
        _pulse(page)
        before = page.locator(".pr-seg b").all_inner_texts()
        monkeypatch.setattr(pr_life, "KEEP_ENDED_MIN", 45)      # #43 was merged 50 minutes ago
        _pulse(page)
        return before, page.locator(".pr-seg b").all_inner_texts()
    (before, after), errors, _ = _open(fn)
    assert errors == []
    assert before == ["loom #41", "loom #42", "loom #43"] and after == ["loom #41", "loom #42"]
