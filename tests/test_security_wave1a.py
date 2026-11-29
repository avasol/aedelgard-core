"""Acceptance tests for Security Wave 1A hardening.

Covers four independent high-leverage fixes:
1. Chat renderer stored XSS: `esc()` escapes quotes and URL regexes never
   swallow inline-code placeholder tokens (`\\u0000C...\\u0000`) into `href`.
2. Baseline Content-Security-Policy + security headers on Tower responses.
3. `REVEAL_TOKEN` scoped strictly to pages that host key-reveal UI
   (`/`, `/chat`, `/keys`, `/key`) and omitted from all other pages.
4. `python <script>.py` removed from `GREEN_PATTERNS` in `harness/safety.py`.
5. Loopback-only (`127.0.0.1`) default bind host in `main.py` (`TOWER_HOST`)
   and `harness/guard_mcp.py`.
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


# ── 1. Chat renderer XSS (source + real Playwright DOM verification) ──────────

def test_chat_html_esc_escapes_quotes_and_blocks_nul_in_urls():
    html = (REPO_ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")

    esc_match = re.search(r"function\s+esc\s*\([^)]*\)\s*\{[^}]+\}", html)
    assert esc_match, "esc() helper not found in chat.html"
    esc_body = esc_match.group(0)
    assert "&quot;" in esc_body, "esc() must escape double quotes"
    assert "&#39;" in esc_body or "&apos;" in esc_body, "esc() must escape single quotes"

    # The bare-URL autolinker must not swallow \u0000 code-span placeholders.
    assert re.search(r"https\?:\\/\\/\[[^\]]*\\u0000[^\]]*\]\+", html), (
        "bare URL autolinker in chat.html must exclude \\u0000 placeholders"
    )


def test_chat_renderer_url_plus_code_span_is_inert_in_browser():
    """Real browser DOM test: `https://example.com` + backtick quote payload
    must never inject an attribute into `<a href=...>`."""
    pytest.importorskip("playwright.sync_api")

    from tests._tower_page import open_page

    payload = 'https://example.com`" onmouseover="alert(1)`'
    history = [
        {"role": "user", "text": "check this"},
        {"role": "assistant", "text": payload},
    ]

    def inspect(page):
        page.wait_for_selector("#thread a", timeout=8000)
        return page.evaluate(
            """() => {
                const thread = document.querySelector('#thread');
                const links = Array.from(thread.querySelectorAll('a')).map(a => ({
                    href: a.getAttribute('href'),
                    text: a.textContent,
                    attrs: Array.from(a.attributes).map(x => x.name),
                }));
                const codes = Array.from(thread.querySelectorAll('code')).map(c => c.textContent);
                const eventNodes = Array.from(thread.querySelectorAll('*')).filter(el =>
                    Array.from(el.attributes).some(a => a.name.toLowerCase().startsWith('on'))
                ).length;
                return { links, codes, eventNodes };
            }"""
        )

    audit, errors, _ = open_page(
        inspect,
        ctx={"body_version": "test", "shell_version": "", "reveal_token": ""},
        api={"/api/history": {"history": history}, "/api/chat/active": {"alive": False}},
    )

    assert not errors, f"Unexpected page errors: {errors}"
    assert audit["eventNodes"] == 0, f"Injected inline event handler found: {audit}"
    assert len(audit["links"]) == 1, f"Expected 1 link, got: {audit}"
    assert audit["links"][0]["href"] == "https://example.com"
    assert any('onmouseover="alert(1)' in c for c in audit["codes"]), (
        f"Expected inert code span containing payload, got: {audit}"
    )


# ── 2. Baseline Content-Security-Policy & security headers ───────────────────

def _make_tower_app(tmp_path, monkeypatch):
    dotenv = tmp_path / ".env"
    dotenv.write_text("TOWER_HOST=127.0.0.1\nTOWER_PORT=8080\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_DOTENV", str(dotenv))
    monkeypatch.setenv("AEDELGARD_DATA_ROOT", str(tmp_path))

    from tower.app import create_tower

    mem = SimpleNamespace(memory_dir=tmp_path / "memory")
    agent = SimpleNamespace(memory=mem)
    app = create_tower(agent=agent, scheduler=None)
    app.config["TESTING"] = True
    return app


def test_tower_sends_baseline_csp_and_security_headers(tmp_path, monkeypatch):
    app = _make_tower_app(tmp_path, monkeypatch)
    client = app.test_client()

    for path in ("/keys", "/palace"):
        resp = client.get(path)
        assert resp.status_code == 200, f"{path} returned {resp.status_code}"
        csp = resp.headers.get("Content-Security-Policy", "")
        assert "default-src 'self'" in csp, f"Missing default-src in CSP on {path}: {csp!r}"
        assert "object-src 'none'" in csp, f"Missing object-src 'none' in CSP on {path}: {csp!r}"
        assert "base-uri 'self'" in csp, f"Missing base-uri 'self' in CSP on {path}: {csp!r}"
        assert "frame-ancestors 'self'" in csp, f"Missing frame-ancestors 'self' in CSP on {path}: {csp!r}"
        assert "form-action 'self'" in csp, f"Missing form-action 'self' in CSP on {path}: {csp!r}"
        assert "connect-src 'self'" in csp, f"Missing connect-src 'self' in CSP on {path}: {csp!r}"
        assert resp.headers.get("X-Content-Type-Options") == "nosniff"
        assert resp.headers.get("Referrer-Policy") == "same-origin"


# ── 3. REVEAL_TOKEN scoped to key-reveal pages only ──────────────────────────

def test_reveal_token_absent_from_non_key_pages(tmp_path, monkeypatch):
    app = _make_tower_app(tmp_path, monkeypatch)
    token = app.config["REVEAL_TOKEN"]
    assert isinstance(token, str) and len(token) >= 24

    # Allowed pages still receive reveal_token in template context.
    from flask import render_template_string
    for allowed_path in ("/", "/chat", "/keys", "/key"):
        with app.test_request_context(allowed_path):
            rendered = render_template_string("{{ reveal_token }}")
            assert rendered == token, f"Expected reveal_token on {allowed_path}"

    # Non-key pages must NOT receive reveal_token in template context or HTML.
    for other_path in ("/palace", "/media", "/scars", "/backup", "/setup", "/guide"):
        with app.test_request_context(other_path):
            rendered = render_template_string("{{ reveal_token }}")
            assert token not in rendered, f"reveal_token leaked into context on {other_path}"


# ── 4. python <script>.py removed from GREEN_PATTERNS ────────────────────────

def test_python_script_rule_removed_from_green_patterns():
    from harness.safety import GREEN_PATTERNS

    for pat in GREEN_PATTERNS:
        assert not re.search(pat, "python x.py"), f"GREEN_PATTERNS still matches python x.py via {pat!r}"
        assert not re.search(pat, "python3 scripts/helper.py"), (
            f"GREEN_PATTERNS still matches python3 scripts/helper.py via {pat!r}"
        )


@pytest.mark.parametrize("cmd", [
    "python x.py",
    "python3 x.py",
    "python scripts/anything.py",
    "python3 /tmp/helper.py",
])
def test_python_script_execution_is_not_green(cmd):
    from harness.safety import classify_command

    tier = classify_command(cmd)
    assert tier != "green", f"{cmd!r} must not auto-approve as green (got {tier!r})"
    assert tier == "yellow", f"{cmd!r} should classify as yellow (got {tier!r})"


# ── 5. Loopback-only default bind host in main.py & harness/guard_mcp.py ─────

def test_main_tower_host_defaults_to_loopback(monkeypatch):
    monkeypatch.delenv("TOWER_HOST", raising=False)
    src = (REPO_ROOT / "main.py").read_text(encoding="utf-8")
    assert 'os.environ.get("TOWER_HOST", "127.0.0.1")' in src, (
        "main.py must default TOWER_HOST to 127.0.0.1, not 0.0.0.0"
    )
    assert 'os.environ.get("TOWER_HOST", "0.0.0.0")' not in src


def test_guard_mcp_defaults_to_loopback(tmp_path):
    from harness import guard_mcp

    cfg = guard_mcp.load(tmp_path)
    assert cfg["host"] == "127.0.0.1", f"guard_mcp default host must be 127.0.0.1, got {cfg['host']!r}"
