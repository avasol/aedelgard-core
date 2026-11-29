"""Browser tests for tool-step polish in tower/templates/chat.html:
1. drone_dispatch with a structured brief object renders brief.goal (never [object Object]).
2. Failed tool steps (✗) render their status/duration badge in var(--bad) rather than var(--ok)
   across remembered turns (cascadeSteps), live chat steps (closeStep), and the forge ledger (forgeClose).
"""
from __future__ import annotations

from pathlib import Path

from jinja2 import Template
from playwright.sync_api import sync_playwright

import _assets

ROOT = Path(__file__).resolve().parent.parent


def _render_chat() -> str:
    return Template((ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")).render(
        body_version="1.28.151-mind", shell_version="0.28.3"
    )


def _make_router(html: str, sse_body: str | None = None):
    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path in ("/", "/chat"):
            return r.fulfill(content_type="text/html", body=html)
        if path == "/api/chat/send" and sse_body is not None:
            return r.fulfill(
                status=200,
                content_type="application/json",
                body='{"turn_id":"t-polish-1"}',
            )
        if path == "/api/chat/events" and sse_body is not None:
            return r.fulfill(
                status=200,
                content_type="text/event-stream",
                body=sse_body,
            )
        if path == "/api/history":
            return r.fulfill(content_type="application/json", body='{"messages":[]}')
        return r.fulfill(content_type="application/json", body="{}")

    return route


def test_browser_drone_dispatch_brief_goal_renders_cleanly():
    """drone_dispatch with a structured brief object must show brief.goal, never [object Object]."""
    html = _render_chat()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            page.route("**/*", _make_router(html))
            page.goto("http://body.test/chat")
            res = page.evaluate(
                """() => ({
                    briefGoal: intentOf('drone_dispatch', JSON.stringify({
                        path: '/repo',
                        brief: { goal: 'Fix tool-step badge colour', files: ['tower/templates/chat.html'] }
                    })),
                    briefNoGoal: intentOf('drone_dispatch', JSON.stringify({
                        path: '/repo',
                        brief: { files: ['tower/templates/chat.html'] }
                    })),
                    briefStr: intentOf('drone_dispatch', JSON.stringify({
                        path: '/repo',
                        brief: 'Plain string brief'
                    })),
                    taskWins: intentOf('drone_dispatch', JSON.stringify({
                        path: '/repo',
                        task: 'Explicit task line',
                        brief: { goal: 'Fallback brief goal' }
                    })),
                    summaryHtml: stepSummary('drone_dispatch', JSON.stringify({
                        brief: { goal: 'Fix tool-step badge colour' }
                    }), false, '42ms \u2713'),
                })"""
            )
        finally:
            browser.close()

    assert res["briefGoal"] == "Dispatch drone Fix tool-step badge colour", res
    assert "[object Object]" not in res["briefGoal"]
    assert res["briefNoGoal"] == "Dispatch drone", res
    assert "[object Object]" not in res["briefNoGoal"]
    assert res["briefStr"] == "Dispatch drone Plain string brief", res
    assert res["taskWins"] == "Dispatch drone Explicit task line", res
    assert "Fix tool-step badge colour" in res["summaryHtml"]
    assert "[object Object]" not in res["summaryHtml"]


def test_browser_failed_tool_step_badge_uses_bad_color_across_surfaces():
    """Failed steps must carry .err, show ✗, and resolve ::after color to var(--bad),
    distinct from passing steps (✓, var(--ok)) in remembered turns, live steps, and forge ledger."""
    html = _render_chat()
    sse_body = (
        'data: {"type":"tool_start","name":"run_shell","input":"{\\"command\\":\\"echo ok\\"}"}\n\n'
        'data: {"type":"tool_done","name":"run_shell","result":"ok"}\n\n'
        'data: {"type":"tool_start","name":"run_shell","input":"{\\"command\\":\\"false\\"}"}\n\n'
        'data: {"type":"tool_done","name":"run_shell","result":"Error: exit status 1"}\n\n'
        'data: {"type":"token","text":"Done."}\n\n'
        'data: {"type":"done"}\n\n'
    )
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            page.route("**/*", _make_router(html, sse_body=sse_body))
            page.goto("http://body.test/chat")

            # 1. Resolve real --ok and --bad colors from the loaded stylesheets (S006).
            tokens = page.evaluate(
                """() => {
                    const probe = (v) => {
                        const d = document.createElement('div');
                        d.style.color = 'var(' + v + ')';
                        document.body.appendChild(d);
                        const c = getComputedStyle(d).color;
                        d.remove();
                        return c;
                    };
                    return { ok: probe('--ok'), bad: probe('--bad') };
                }"""
            )
            assert tokens["ok"] and tokens["bad"] and tokens["ok"] != tokens["bad"], tokens

            # 2. Remembered turns via window.cascadeSteps(...)
            remembered = page.evaluate(
                """() => {
                    const wrap = window.cascadeSteps([
                        { tool: 'run_shell', in: '{"command":"pytest"}', ms: 120, ok: true, out: 'passed' },
                        { tool: 'run_shell', in: '{"command":"false"}', ms: 45, ok: false, out: 'Error: exit 1' },
                    ]);
                    document.body.appendChild(wrap);
                    const rows = Array.from(wrap.querySelectorAll('details.step'));
                    const info = rows.map(r => {
                        const s = r.querySelector('summary');
                        return {
                            hasErr: r.classList.contains('err'),
                            dataMs: s.getAttribute('data-ms'),
                            afterColor: getComputedStyle(s, '::after').color,
                        };
                    });
                    wrap.remove();
                    return info;
                }"""
            )
            assert len(remembered) == 2
            assert not remembered[0]["hasErr"]
            assert remembered[0]["dataMs"].endswith("\u2713")
            assert remembered[0]["afterColor"] == tokens["ok"], (remembered[0], tokens)

            assert remembered[1]["hasErr"], remembered[1]
            assert remembered[1]["dataMs"].endswith("\u2717"), remembered[1]
            assert remembered[1]["afterColor"] == tokens["bad"], (remembered[1], tokens)

            # 3. Live view (closeStep) + Forge ledger (forgeClose) via real async SSE stream
            page.locator("#input").fill("run check")
            page.locator("#send").click()
            page.wait_for_function(
                "() => document.querySelectorAll('#forgeList details.step summary[data-ms]').length === 2"
            )
            live_and_forge = page.evaluate(
                """() => {
                    const grab = (sel) => Array.from(document.querySelectorAll(sel)).map(r => {
                        const s = r.querySelector('summary');
                        return {
                            hasErr: r.classList.contains('err'),
                            dataMs: s.getAttribute('data-ms'),
                            afterColor: getComputedStyle(s, '::after').color,
                        };
                    });
                    return {
                        live: grab('.msg .steps details.step'),
                        forge: grab('#forgeList details.step'),
                    };
                }"""
            )
        finally:
            browser.close()

    for surface in ("live", "forge"):
        rows = live_and_forge[surface]
        assert len(rows) == 2, (surface, rows)
        assert not rows[0]["hasErr"], (surface, rows[0])
        assert rows[0]["dataMs"].endswith("\u2713"), (surface, rows[0])
        assert rows[0]["afterColor"] == tokens["ok"], (surface, rows[0], tokens)

        assert rows[1]["hasErr"], (surface, rows[1])
        assert rows[1]["dataMs"].endswith("\u2717"), (surface, rows[1])
        assert rows[1]["afterColor"] == tokens["bad"], (surface, rows[1], tokens)
