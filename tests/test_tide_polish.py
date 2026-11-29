"""Acceptance tests for #tide drone list polish (backend timers/pruning + UI layout)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from jinja2 import Template

from harness import drone_tide

NOW = datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc)


def _iso(sec_ago: int) -> str:
    return (NOW - timedelta(seconds=sec_ago)).isoformat()


def _mk(jid, convoy=None, started=3600, ended=3000, verdict="pass", steps=6,
        max_steps=None, task="Polish drone list layout"):
    return {
        "id": jid,
        "model": "m1",
        "verdict": verdict,
        "steps": steps,
        "usd": 0.015,
        "convoy": convoy,
        "task": task,
        "started_at": _iso(started),
        "ended_at": _iso(ended),
        "max_steps": max_steps,
    }


def _run(jid, convoy=None, started=600, activity=5, steps=12, max_steps=60,
         task="Active worker task"):
    return {
        "id": jid,
        "model": "m1",
        "task": task,
        "started_at": _iso(started),
        "last_activity_at": _iso(activity),
        "convoy": convoy,
        "steps": steps,
        "max_steps": max_steps,
        "max_usd": 2.0,
    }


# ── Backend: harness/drone_tide.py ──────────────────────────────────────────

def test_finished_group_freezes_elapsed_at_latest_ended():
    """Completed solo & convoy groups must freeze elapsed_s at latest_ended - earliest."""
    solo_old = _mk("s1", convoy=None, started=180000, ended=179400)  # ran 600s, 2 days ago
    convoy_a = _mk("c1", convoy="cv", started=5000, ended=4700)      # ran 300s
    convoy_b = _mk("c2", convoy="cv", started=4900, ended=4200)      # ended latest -> span 800s
    active_solo = _run("a1", convoy=None, started=120, activity=2)   # still running -> 120s

    snap = drone_tide.snapshot(
        [active_solo],
        [(solo_old, "done"), (convoy_a, "done"), (convoy_b, "done")],
        now=NOW,
    )
    by_key = {
        (g["convoy"] or g["lanes"][0]["id"]): g
        for g in snap["groups"]
    }
    assert by_key["s1"]["elapsed_s"] == 600
    assert by_key["cv"]["elapsed_s"] == 800
    assert by_key["a1"]["elapsed_s"] == 120


def test_done_phase_marker_expires_after_linger():
    """Markers in state='done' (via completed/waiting_user phase) expire after linger_s."""
    stale_done = _mk("old1", started=20000, ended=19500)
    fresh_done = _mk("new1", started=400, ended=60)
    snap = drone_tide.snapshot(
        [],
        [(stale_done, "done"), (fresh_done, "done")],
        now=NOW,
        phases={"old1": "completed", "new1": "waiting_user"},
    )
    ids = [l["id"] for g in snap["groups"] for l in g["lanes"]]
    assert ids == ["new1"]


def test_running_solo_job_does_not_resurrect_expired_solo_jobs():
    """A running solo job (convoy=None) must NEVER keep expired solo jobs pinned in the Tide."""
    running = [{
        "id": "solo_live_001",
        "convoy": None,
        "started_at": _iso(120),
        "last_activity": _iso(5),
        "steps": 17,
        "max_steps": 80,
        "task": "Active solo job",
    }]
    markers = [
        ({
            "id": "solo_old_001",
            "convoy": None,
            "started_at": _iso(7200),
            "ended_at": _iso(3600),  # 60 min ago (> 900 s linger)
            "steps": 120,
            "max_steps": 120,
            "verdict": "fail",
        }, "delivered"),
        ({
            "id": "solo_recent_001",
            "convoy": None,
            "started_at": _iso(600),
            "ended_at": _iso(120),  # 2 min ago (within linger)
            "steps": 12,
            "max_steps": 80,
            "verdict": "pass",
        }, "delivered"),
    ]
    snap = drone_tide.snapshot(running, markers, now=NOW, linger_s=900)
    ids = [l["id"] for g in snap["groups"] for l in g["lanes"]]
    assert "solo_live_001" in ids
    assert "solo_recent_001" in ids
    assert "solo_old_001" not in ids, f"Expired solo job resurrected by active_convoys={{None}}: {ids}"


def test_finished_groups_sorted_most_recent_first():
    """Active groups stay first; finished groups sort newest ended_at first."""
    older = _mk("older", started=700, ended=500)
    newer = _mk("newer", started=300, ended=30)
    active = _run("active", started=100, activity=2)

    snap = drone_tide.snapshot(
        [active],
        [(older, "done"), (newer, "done")],
        now=NOW,
    )
    order = [g["lanes"][0]["id"] for g in snap["groups"]]
    assert order == ["active", "newer", "older"]


# ── Browser UI: tower/templates/chat.html ───────────────────────────────────

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
import _assets  # noqa: E402

TEMPLATE_SRC = (
    Path(__file__).resolve().parents[1] / "tower/templates/chat.html"
).read_text(encoding="utf-8")
HTML = Template(TEMPLATE_SRC).render(body_version="t", shell_version="")


def _open_tide(snap):
    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path == "/":
            return r.fulfill(content_type="text/html", body=HTML)
        if path == "/api/drone/tide":
            return r.fulfill(content_type="application/json", body=json.dumps(snap))
        if path == "/api/drone":
            return r.fulfill(
                content_type="application/json",
                body=json.dumps({"selected": {"id": "flash", "model": "deepseek-flash"}}),
            )
        payload = {"history": []} if path == "/api/history" else {}
        return r.fulfill(content_type="application/json", body=json.dumps(payload))

    p = sync_playwright().start()
    browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
    page = browser.new_page(viewport={"width": 1600, "height": 1000})
    page.add_init_script(
        "window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}"
        "close(){this.readyState=2;}};EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;"
    )
    page.route("**/*", route)
    page.goto("http://body.test/")
    page.wait_for_timeout(450)

    def close():
        browser.close()
        p.stop()

    return page, close


def _make_lane(jid, state, steps, max_steps=None, verdict="pass", task="Fix CORS preflight"):
    return {
        "id": jid,
        "convoy": None,
        "task": task,
        "state": state,
        "verdict": verdict,
        "steps": steps,
        "max_steps": max_steps,
        "usd": 0.012,
        "started_at": _iso(300),
        "ended_at": None if state in ("running", "stalled") else _iso(60),
        "last_activity_at": _iso(5),
        "elapsed_s": 240,
        "silent_s": 5 if state == "running" else None,
        "last_tool": "run_tests",
    }


def test_tide_panel_scroll_cap_cards_verdict_badges_and_task_snippet():
    groups = [
        {
            "convoy": None,
            "lanes": [_make_lane("run000000001", "running", 22, max_steps=60, verdict=None,
                                 task="Build tide polish <img src=x onerror=window.__xss=1>")],
            "counts": {"running": 1, "stalled": 0, "finished": 0, "reviewing": 0, "done": 0},
            "total": 1,
            "started_at": _iso(300),
            "elapsed_s": 300,
            "first_ended_at": None,
            "hold_ends_at": None,
            "summary": "run000000001 · running · step 22/60",
        }
    ]
    for i in range(10):
        verdict = "pass" if i % 2 == 0 else "fail"
        jid = f"done000000{i:02d}"
        ms = 20 if i in (2, 3) else None
        groups.append({
            "convoy": None,
            "lanes": [_make_lane(jid, "done", 6 + i, max_steps=ms, verdict=verdict,
                                 task=f"Completed task number {i}")],
            "counts": {"running": 0, "stalled": 0, "finished": 0, "reviewing": 0, "done": 1},
            "total": 1,
            "started_at": _iso(600 + i * 10),
            "elapsed_s": 120,
            "first_ended_at": _iso(480 + i * 10),
            "hold_ends_at": None,
            "summary": f"{jid} · done · step {6 + i}",
        })

    snap = {
        "now": NOW.isoformat(),
        "at_work": 1,
        "stalled": 0,
        "stall_s": 900,
        "deadline_s": 2700,
        "groups": groups,
    }
    page, close = _open_tide(snap)
    try:
        # Starts collapsed to the compact topbar #tideChip by default
        collapsed_default = page.evaluate("getComputedStyle(document.getElementById('tide')).display === 'none'")
        assert collapsed_default, "Expected #tide collapsed by default on fresh load"
        page.click("#tideChip")
        info = page.evaluate("""() => {
            const tide = document.getElementById('tide');
            const ts = getComputedStyle(tide);
            const firstGrp = tide.querySelector('.tide-group');
            const gs = getComputedStyle(firstGrp);
            const doneLane = tide.querySelector('.tide-lane[data-job="done00000000"]');
            const failLane = tide.querySelector('.tide-lane[data-job="done00000001"]');
            const passCellLane = tide.querySelector('.tide-lane[data-job="done00000002"]');
            const failCellLane = tide.querySelector('.tide-lane[data-job="done00000003"]');
            const doneCells = doneLane.querySelector('.tide-cells');
            const passMeta = doneLane.querySelector('.tide-meta');
            const failMeta = failLane.querySelector('.tide-meta');
            const passCell = passCellLane.querySelector('.tide-cell.used');
            const failCell = failCellLane.querySelector('.tide-cell.used');
            const firstHead = firstGrp.querySelector('.tide-head');
            const firstTask = firstGrp.querySelector('.tide-task');
            return {
                tideHeight: tide.getBoundingClientRect().height,
                tideMaxHeight: ts.maxHeight,
                tideOverflowY: ts.overflowY,
                groupBorderBottom: gs.borderBottomStyle,
                groupBorderTop: gs.borderTopStyle,
                groupPaddingTop: parseFloat(gs.paddingTop),
                doneCellsDisplay: getComputedStyle(doneCells).display,
                doneCellsWidth: doneCells.getBoundingClientRect().width,
                passVerdictAttr: passMeta.getAttribute('data-verdict'),
                failVerdictAttr: failMeta.getAttribute('data-verdict'),
                passColor: getComputedStyle(passMeta).color,
                failColor: getComputedStyle(failMeta).color,
                passCellBg: passCell ? getComputedStyle(passCell).backgroundColor : '',
                failCellBg: failCell ? getComputedStyle(failCell).backgroundColor : '',
                firstHeadText: firstHead.textContent,
                firstTaskText: firstTask ? firstTask.textContent : '',
                xss: !!window.__xss,
                imgs: tide.querySelectorAll('img').length,
            };
        }""")
    finally:
        close()

    # Responsive scroll cap keeps #tide compact even on laptop viewports
    assert info["tideOverflowY"] in ("auto", "scroll"), info
    assert info["tideHeight"] <= 260, info
    # Groups have visible card/divider separation
    assert (info["groupBorderBottom"] != "none" or info["groupBorderTop"] != "none"), info
    assert info["groupPaddingTop"] >= 6, info
    # Null-max_steps completed lane collapses the empty progress bar cleanly
    assert info["doneCellsDisplay"] == "none" or info["doneCellsWidth"] == 0, info
    # Semantic pass/fail badges AND progress cells have distinct colours
    assert info["passVerdictAttr"] == "pass" and info["failVerdictAttr"] == "fail", info
    assert info["passColor"] != info["failColor"], info
    assert info["passCellBg"] and info["failCellBg"] and info["passCellBg"] != info["failCellBg"], info
    # Solo job preserves 'Solo job' label AND shows safe task snippet
    assert "Solo job" in info["firstHeadText"], info
    assert "Build tide polish" in info["firstTaskText"], info
    assert not info["xss"] and info["imgs"] == 0, info


def test_tide_css_and_js_extracted_to_static_assets():
    """Tide CSS and JS live in tower/static/tide.{css,js} so chat.html stays below its 4550-line ceiling."""
    repo_root = Path(__file__).resolve().parent.parent
    chat_html = (repo_root / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    tide_css = repo_root / "tower" / "static" / "tide.css"
    tide_js = repo_root / "tower" / "static" / "tide.js"

    assert tide_css.is_file(), "Expected extracted stylesheet tower/static/tide.css"
    assert tide_js.is_file(), "Expected extracted script tower/static/tide.js"
    assert "/static/tide.css" in chat_html, "chat.html must load /static/tide.css"
    assert "/static/tide.js" in chat_html, "chat.html must load /static/tide.js"

    # Inline Tide CSS/JS blocks are removed from chat.html
    assert "function _tideRender(" not in chat_html, "_tideRender must move to tower/static/tide.js"
    assert ".tide-lane[data-verdict=\"fail\"]" not in chat_html, "Tide CSS rules must move to tower/static/tide.css"

    # Extracted files carry the Tide rules and renderer
    css_text = tide_css.read_text(encoding="utf-8")
    js_text = tide_js.read_text(encoding="utf-8")
    assert "#tide.collapsed" in css_text
    assert '.tide-lane[data-verdict="fail"]' in css_text
    assert "function _tideRender(" in js_text
    assert "aedelgard.tide.open" in js_text

    # chat.html stays comfortably under the 4550-line seam ceiling
    assert len(chat_html.splitlines()) <= 4550, (
        f"chat.html still exceeds 4550 lines: {len(chat_html.splitlines())}"
    )
