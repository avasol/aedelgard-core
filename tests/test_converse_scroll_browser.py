"""Browser verification: Converse scroll lands at bottom on first open from Status,
and preserves scroll position if the operator had scrolled up before switching views.
"""
from __future__ import annotations

import time

from _fidelity import DRONE, LEVEL, MODEL
from _tower_page import open_page

INIT = (
    "window.streams=[];window.EventSource=class{constructor(u){this.url=u;this.readyState=1;"
    "streams.push(this);}close(){this.readyState=2;}};"
    "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;"
)


def _long_history(count: int = 40) -> list[dict]:
    base = int(time.time()) - count * 60
    items = []
    for i in range(count):
        role = "user" if i % 2 == 0 else "assistant"
        items.append(
            {
                "role": role,
                "content": f"Message {i + 1}: " + ("scrolling history verification line. " * 6),
                "ts": base + i * 60,
            }
        )
    return items


def _api() -> dict:
    return {
        "/api/history": {"history": _long_history(40)},
        "/api/model": MODEL,
        "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL,
        "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False},
        "/api/approvals": {"pending": [], "closed": []},
        "/api/cascade/summary": {"counts": {}},
        "/api/activity": {
            "brain_busy": False,
            "active_channels": [],
            "background": [],
            "drone_running": 0,
            "drone_waiting": 0,
            "pending_wake": False,
            "heartbeat": {"enabled": False},
            "next_action": {"state": "ready", "owner": "none", "counts": {}},
        },
        "/api/readiness": {"ready": True, "summary": "memory, dreams, tools and disk ready"},
        "/api/palace-stats": {
            "drawers": 1200,
            "kg_active": 40,
            "queue_pending": 0,
            "queue_warn": False,
            "chroma_warn": False,
            "chroma_mb": 12.0,
        },
        "/api/sync/shadow": {
            "aedk_present": True,
            "continuous": True,
            "dirty": False,
            "last_push_at": time.time() - 30,
            "last_result": "ok",
        },
        "/api/status/view": {
            "ready": True,
            "mind": "1.28.148-mind",
            "shell": "0.28.3",
            "brain": {"provider": "test", "model": "test-model"},
            "channels": [],
            "whatsnew": [],
        },
        "/api/triad": {"triad": {"skills": [], "evidence": [], "prompt_studio": {"buckets": []}}},
    }


def _scroll_metrics(page) -> dict:
    return page.evaluate(
        """() => {
            const s = document.getElementById('scroll');
            return {
                top: s ? s.scrollTop : -1,
                height: s ? s.scrollHeight : -1,
                client: s ? s.clientHeight : -1,
            };
        }"""
    )


def _wait_history_loaded(page) -> None:
    page.wait_for_function(
        "() => document.querySelectorAll('#thread .msg').length >= 40"
    )


def _wait_frames(page, count: int = 2) -> None:
    page.evaluate(
        """(n) => new Promise(resolve => {
            let i = 0;
            function step() {
                if (++i >= n) resolve();
                else requestAnimationFrame(step);
            }
            requestAnimationFrame(step);
        })""",
        count,
    )


def _open_converse(page) -> None:
    page.click("#triadTabs [data-pillar='mind']")
    page.wait_for_function(
        "() => { const c = document.querySelector('.chatcol'); return c && c.style.display !== 'none'; }"
    )
    _wait_frames(page, 3)


def test_first_open_from_status_scrolls_to_bottom():
    def run(page):
        _wait_history_loaded(page)
        _open_converse(page)
        m = _scroll_metrics(page)
        assert m["height"] > m["client"], f"Expected overflowing thread, got {m}"
        assert m["top"] > 0, f"Expected Converse to scroll past top on first open, got {m}"
        assert m["top"] + m["client"] >= m["height"] - 24, (
            f"Expected Converse to land at bottom on first open from Status, got {m}"
        )

    open_page(
        "chat.html",
        "/",
        run,
        fragment="#status",
        ctx={"body_version": "t", "shell_version": ""},
        api=_api(),
        viewport=(1280, 800),
        init_script=INIT,
    )


def test_preserves_scroll_position_when_scrolled_up():
    def run(page):
        _wait_history_loaded(page)
        _open_converse(page)
        m0 = _scroll_metrics(page)
        assert m0["height"] > m0["client"] + 400, f"Expected enough scroll room, got {m0}"

        target_top = 120
        page.evaluate("(y) => { document.getElementById('scroll').scrollTop = y; }", target_top)
        _wait_frames(page, 2)

        page.click("[data-door='your_mind']")
        page.wait_for_function(
            "() => { const c = document.querySelector('.chatcol'); return c && c.style.display === 'none'; }"
        )
        page.click("[data-door='workspace']")
        page.wait_for_function(
            "() => { const c = document.querySelector('.chatcol'); return c && c.style.display !== 'none'; }"
        )
        _wait_frames(page, 3)

        m1 = _scroll_metrics(page)
        assert abs(m1["top"] - target_top) <= 8, (
            f"Expected scroll position ~{target_top} to be preserved after switching away and back, got {m1}"
        )

    open_page(
        "chat.html",
        "/",
        run,
        fragment="#status",
        ctx={"body_version": "t", "shell_version": ""},
        api=_api(),
        viewport=(1280, 800),
        init_script=INIT,
    )


def test_preserves_scroll_position_across_multiple_canvas_doors():
    def run(page):
        _wait_history_loaded(page)
        _open_converse(page)

        target_top = 140
        page.evaluate("(y) => { document.getElementById('scroll').scrollTop = y; }", target_top)
        _wait_frames(page, 2)

        page.click("#triadTabs [data-pillar='knowledge']")
        page.wait_for_function(
            "() => { const c = document.querySelector('.chatcol'); return c && c.style.display === 'none'; }"
        )
        page.click("[data-door='evidence']")
        _wait_frames(page, 2)

        _open_converse(page)

        m1 = _scroll_metrics(page)
        assert abs(m1["top"] - target_top) <= 8, (
            f"Expected scroll position ~{target_top} to survive multiple canvas hops, got {m1}"
        )

    open_page(
        "chat.html",
        "/",
        run,
        fragment="#status",
        ctx={"body_version": "t", "shell_version": ""},
        api=_api(),
        viewport=(1280, 800),
        init_script=INIT,
    )


def test_returns_to_bottom_when_pinned_at_bottom():
    def run(page):
        _wait_history_loaded(page)
        _open_converse(page)
        page.evaluate("() => { const s = document.getElementById('scroll'); s.scrollTop = s.scrollHeight; }")
        _wait_frames(page, 2)

        page.click("[data-door='your_mind']")
        page.wait_for_function(
            "() => { const c = document.querySelector('.chatcol'); return c && c.style.display === 'none'; }"
        )
        page.click("[data-door='workspace']")
        page.wait_for_function(
            "() => { const c = document.querySelector('.chatcol'); return c && c.style.display !== 'none'; }"
        )
        _wait_frames(page, 3)

        m1 = _scroll_metrics(page)
        assert m1["top"] > 0 and m1["top"] + m1["client"] >= m1["height"] - 24, (
            f"Expected Converse to stay pinned at bottom after round-trip, got {m1}"
        )

    open_page(
        "chat.html",
        "/",
        run,
        fragment="#status",
        ctx={"body_version": "t", "shell_version": ""},
        api=_api(),
        viewport=(1280, 800),
        init_script=INIT,
    )
