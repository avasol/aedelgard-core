"""Acceptance tests for Clickable Links Everywhere & Safe Artifact Serving.

Covers three pillars:
1. Tower chat markdown renderer (`tower/templates/chat.html` `md()`):
   - Renders safe same-origin Markdown links `[label](/path)` as clickable `<a>`
     while refusing protocol-relative `//evil` and `javascript:` / `data:` URLs.
   - Renders pure-URL inline code spans (`` `https://...` ``) as clickable
     `<a href="..."><code>...</code></a>`, while keeping non-URL code spans plain.
   - Renders `[media:<hex>]` tokens in prose as clickable `/api/media/<id>` links.
2. Safe artifact serving (`tower/artifact_routes.py`, registered in `tower/next_ui.py`):
   - `GET /api/artifact?path=<relpath>` serves files strictly under
     `memory/media/outbox/`, `memory/reports/`, or `notarized/`.
   - Sets `Content-Security-Policy: sandbox` on HTML and SVG responses.
   - Rejects path traversal (`..`), absolute paths, symlinks escaping the allowed
     directory, and sensitive files (`.env`, `local-keyring.enc`).
3. Constitution article `The Links` (`harness/constitution.py` + `harness/memory.py`):
   - Registered in `ARTICLES` with id `"links"` right after `"grid"`, which follows `"pills"`.
   - Injected into the cached stable prompt block via `MemoryManager.build_stable_text()`.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


def _extract_md_js() -> str:
    html = (REPO / "tower/templates/chat.html").read_text(encoding="utf-8")
    m_esc = re.search(r"function esc\([^)]*\)\{[^}]+\}", html)
    assert m_esc, "esc() helper not found in chat.html"
    start = html.index("  function md(src){")
    end = html.index("\n  function renderAssistantFinal(", start)
    # Trim any unrelated helper between md() and renderAssistantFinal()
    chunk = html[start:end]
    # Find the closing brace of md() by tracking depth
    depth = 0
    started = False
    md_end = len(chunk)
    for idx, ch in enumerate(chunk):
        if ch == "{":
            depth += 1
            started = True
        elif ch == "}":
            depth -= 1
            if started and depth == 0:
                md_end = idx + 1
                break
    return m_esc.group(0) + "\n" + chunk[:md_end]


def _run_md(inputs: list[str]) -> list[str]:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available for JS md() unit test")
    js = _extract_md_js()
    driver = (
        js
        + "\nconst inputs = "
        + json.dumps(inputs)
        + ";\nconsole.log(JSON.stringify(inputs.map(s => md(s))));\n"
    )
    proc = subprocess.run(
        [node, "-e", driver],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    return json.loads(proc.stdout)


class TestChatMarkdownLinks:
    def test_relative_tower_and_artifact_links_render_clickable(self):
        out = _run_md([
            "Open [Keys](/keys) or [Schematic](/api/artifact?path=memory/media/outbox/chart.png) now.",
            "External [Docs](https://example.com/docs) works too.",
        ])
        assert '<a href="/keys"' in out[0]
        assert ">Keys</a>" in out[0]
        assert '<a href="/api/artifact?path=memory/media/outbox/chart.png"' in out[0]
        assert ">Schematic</a>" in out[0]
        assert '<a href="https://example.com/docs" target="_blank" rel="noopener noreferrer">Docs</a>' in out[1]

    def test_unsafe_schemes_and_protocol_relative_links_are_refused(self):
        out = _run_md([
            "Bad [evil](//evil.example/phish) and [xss](javascript:alert(1)) and [d](data:text/html,hi).",
        ])[0]
        assert 'href="//evil.example' not in out
        assert "javascript:" not in out.lower() or "<a " not in out
        assert 'href="data:' not in out

    def test_pure_url_inline_code_span_is_clickable_while_commands_stay_plain(self):
        out = _run_md([
            "Visit `https://example.com/oauth/setup` to continue.",
            "Run `curl https://example.com/health` in shell.",
            "Use `local_var` here.",
        ])
        assert '<a href="https://example.com/oauth/setup" target="_blank" rel="noopener noreferrer"><code>https://example.com/oauth/setup</code></a>' in out[0]
        assert "<a " not in out[1]
        assert "<code>curl https://example.com/health</code>" in out[1]
        assert "<a " not in out[2]
        assert "<code>local_var</code>" in out[2]

    def test_media_token_in_prose_renders_as_clickable_link(self):
        mid = "a" * 32
        mid64 = "b" * 64
        out = _run_md([
            f"Inspect [media:{mid}] and [media:{mid64}] directly.",
            f"Literal `[media:{mid}]` stays code.",
        ])
        assert f'href="/api/media/{mid}"' in out[0]
        assert f'href="/api/media/{mid64}"' in out[0]
        assert "<a " not in out[1]
        assert f"<code>[media:{mid}]</code>" in out[1]


class TestArtifactRoute:
    @pytest.fixture()
    def client_and_root(self, tmp_path):
        from flask import Flask
        from tower.artifact_routes import register_artifact_routes

        (tmp_path / "memory" / "media" / "outbox").mkdir(parents=True)
        (tmp_path / "memory" / "reports").mkdir(parents=True)
        (tmp_path / "notarized" / "general").mkdir(parents=True)
        (tmp_path / ".env").write_text("SECRET=topsecret\n", encoding="utf-8")
        (tmp_path / "local-keyring.enc").write_bytes(b"sealed")

        app = Flask(__name__)
        register_artifact_routes(app, tmp_path)
        return app.test_client(), tmp_path

    def test_serves_allowed_png_md_html_and_svg_with_sandbox_csp(self, client_and_root):
        client, root = client_and_root
        png = root / "memory" / "media" / "outbox" / "diagram.png"
        png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
        rep = root / "memory" / "reports" / "summary.html"
        rep.write_text("<html><body>ok</body></html>", encoding="utf-8")
        svg = root / "memory" / "media" / "outbox" / "logo.svg"
        svg.write_text("<svg xmlns='http://www.w3.org/2000/svg'></svg>", encoding="utf-8")
        note = root / "notarized" / "general" / "brief.md"
        note.write_text("# Brief\n", encoding="utf-8")

        r_png = client.get("/api/artifact?path=memory/media/outbox/diagram.png")
        assert r_png.status_code == 200
        assert r_png.mimetype == "image/png"

        r_dl = client.get("/api/artifact?path=memory/media/outbox/diagram.png&download=1")
        assert r_dl.status_code == 200
        assert "attachment" in r_dl.headers.get("Content-Disposition", "")
        assert "diagram.png" in r_dl.headers.get("Content-Disposition", "")

        r_html = client.get("/api/artifact?path=memory/reports/summary.html")
        assert r_html.status_code == 200
        assert "sandbox" in r_html.headers.get("Content-Security-Policy", "")

        r_svg = client.get("/api/artifact?path=memory/media/outbox/logo.svg")
        assert r_svg.status_code == 200
        assert "sandbox" in r_svg.headers.get("Content-Security-Policy", "")

        r_note = client.get("/api/artifact?path=notarized/general/brief.md")
        assert r_note.status_code == 200
        assert b"# Brief" in r_note.data

    def test_rejects_traversal_secrets_and_symlink_escapes(self, client_and_root):
        client, root = client_and_root
        outside = root.parent / "outside_secret.txt"
        outside.write_text("nope", encoding="utf-8")
        link = root / "memory" / "media" / "outbox" / "escape.txt"
        link.symlink_to(outside)

        for bad in (
            "",
            ".env",
            "local-keyring.enc",
            "/etc/passwd",
            "memory/media/outbox/../../../.env",
            "memory/reports/../../local-keyring.enc",
            "memory/media/outbox/escape.txt",
            "memory\\media\\outbox\\diagram.png",
            "config/SOUL.md",
        ):
            resp = client.get(f"/api/artifact?path={bad}")
            assert resp.status_code in (400, 403), f"expected 400/403 for {bad!r}, got {resp.status_code}"

        missing = client.get("/api/artifact?path=memory/media/outbox/does_not_exist.png")
        assert missing.status_code == 404

    def test_next_ui_registers_artifact_routes(self):
        src = (REPO / "tower/next_ui.py").read_text(encoding="utf-8")
        assert "register_artifact_routes" in src


class TestLinksConstitution:
    def test_links_article_in_constitution_and_prompt(self, tmp_path):
        from harness import constitution
        from harness.memory import MemoryManager

        ids = [a["id"] for a in constitution.ARTICLES]
        assert "links" in ids
        assert ids.index("links") == ids.index("grid") + 1 == ids.index("pills") + 2
        assert "links" in constitution.ARTICLE_IDS
        art = next(a for a in constitution.ARTICLES if a["id"] == "links")
        assert art["title"] == "The Links"
        assert art["text"] == constitution.LINKS
        assert "/api/artifact" in constitution.LINKS
        assert "/api/media/" in constitution.LINKS

        cfg = tmp_path / "config"
        cfg.mkdir()
        (cfg / "SOUL.md").write_text("# Soul\n\nI am.", encoding="utf-8")
        mm = MemoryManager(config_dir=str(cfg), memory_dir=str(tmp_path / "memory"))
        stable = mm.build_stable_text()
        assert "# The Constitution — The Links" in stable
        assert constitution.LINKS in stable
