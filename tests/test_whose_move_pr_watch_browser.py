"""Browser acceptance tests for Tower PR-watch status in hover, status line, and signal bar."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from jinja2 import Template

import _assets
import _browser_pool

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright  # noqa: F841

ROOT = Path(__file__).resolve().parents[1]
HTML = Template((ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")).render(
    body_version="t", shell_version=""
)


def _check_page(pr_watch_count: int) -> dict:
    activity = {
        "brain_busy": False,
        "drone_running": 0,
        "drone_waiting": 0,
        "next_action": {"state": "ready", "owner": "none", "counts": {}},
        "heartbeat": {"enabled": False, "interval": 0, "started_at": None, "topic": None},
        "pending_wake": False,
        "pr_watch": pr_watch_count,
    }

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path == "/":
            return r.fulfill(content_type="text/html", body=HTML)
        if path == "/api/activity":
            return r.fulfill(content_type="application/json", body=json.dumps(activity))
        if path == "/api/drone":
            return r.fulfill(
                content_type="application/json",
                body=json.dumps({"selected": {"id": "flash", "model": "deepseek-flash"}}),
            )
        if path == "/api/model":
            return r.fulfill(
                content_type="application/json",
                body=json.dumps(
                    {
                        "current": "claude-test",
                        "provider": "anthropic",
                        "models": [{"id": "claude-test", "label": "Claude Test"}],
                    }
                ),
            )
        if path == "/api/readiness":
            return r.fulfill(
                content_type="application/json",
                body=json.dumps({"ready": True, "checks": []}),
            )
        payload = {"history": []} if path == "/api/history" else {}
        return r.fulfill(content_type="application/json", body=json.dumps(payload))

    with _browser_pool.open_browser_page(args=("--no-sandbox",)) as page:
        page.add_init_script(
            "window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}"
            "close(){this.readyState=2;}};EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;"
        )
        page.route("**/*", route)
        page.goto("http://body.test/")
        page.wait_for_function(
            """() => {
              const sl = document.getElementById('slWhose');
              const b = document.getElementById('brainPill');
              return !!(sl && b && /Watching|Nothing waiting/.test(sl.textContent || '')
                        && /Watching|Nothing waiting/.test(b.title || ''));
            }""",
            timeout=5000,
        )
        return page.evaluate(
            """() => {
              const sl = document.getElementById('slWhose');
              const b = document.getElementById('brainPill');
              const d = document.getElementById('dronePill');
              const lead = document.getElementById('sigLead');
              const sheets = Array.from(document.styleSheets).map(s => ({
                href: s.href || 'inline',
                rules: s.cssRules ? s.cssRules.length : -1,
              }));
              return {
                sl_text: sl ? sl.textContent : null,
                sl_watching: sl ? sl.classList.contains('watching') : false,
                bt: b ? b.title : null,
                dt: d ? d.title : null,
                lead_state: lead ? lead.dataset.state : null,
                lead_text: lead ? lead.dataset.text : null,
                sheets,
              };
            }"""
        )


def test_tower_chat_renders_pr_watch_in_hover_and_status_line():
    f1 = _check_page(1)
    assert any("aedelgard-chat.css" in s["href"] and s["rules"] > 0 for s in f1["sheets"])
    assert any("aedelgard-uniform.css" in s["href"] and s["rules"] > 0 for s in f1["sheets"])
    assert f1["sl_text"] == "Watching 1 PR"
    assert f1["sl_watching"] is True
    assert "Watching 1 PR" in f1["bt"] and "Watching 1 PR" in f1["dt"]
    assert f1["lead_state"] == "watch" and f1["lead_text"] == "Watching 1 PR"

    f3 = _check_page(3)
    assert f3["sl_text"] == "Watching 3 PRs"
    assert f3["sl_watching"] is True
    assert "Watching 3 PRs" in f3["bt"] and "Watching 3 PRs" in f3["dt"]
    assert f3["lead_state"] == "watch" and f3["lead_text"] == "Watching 3 PRs"

    f0 = _check_page(0)
    assert f0["sl_text"] == "Nothing waiting"
    assert f0["sl_watching"] is False
    assert f0["lead_state"] == "idle" and f0["lead_text"] == "Nothing waiting"
