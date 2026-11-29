"""Acceptance tests for 1.28.83-mind + 1.28.86-mind:
1. Readiness and workspace_live count drawers via read-only SQLite on chroma.sqlite3
   without opening ChromaBackend / HNSW in HTTP polling paths.
2. boot_noise_purge() performs a fast read-only SQLite pre-check for noise
   candidates (>=1000 chars) and writes noise_purge.done without opening
   ChromaBackend or running shutil.copytree when no noise drawers exist.
3. body_launch.py dispatches tray _check_update work on a daemon thread so the
   Win32 tray WndProc never blocks on network/disk I/O.
4. chat.html removes the legacy #aeUniformNav / #aeAnchor dropdown command button
   and renders the unified 6-door #mayaSidebar in Chromium.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from jinja2 import Template

import _assets

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def _create_sqlite_palace(palace_dir: Path, docs: list[tuple[str, str]]) -> None:
    palace_dir.mkdir(parents=True, exist_ok=True)
    db_path = palace_dir / "chroma.sqlite3"
    con = sqlite3.connect(str(db_path))
    try:
        con.execute("CREATE TABLE embeddings (id INTEGER PRIMARY KEY, embedding_id TEXT)")
        con.execute(
            "CREATE TABLE embedding_metadata (id INTEGER, key TEXT, string_value TEXT)"
        )
        for idx, (eid, doc) in enumerate(docs, start=1):
            con.execute(
                "INSERT INTO embeddings (id, embedding_id) VALUES (?, ?)", (idx, eid)
            )
            con.execute(
                "INSERT INTO embedding_metadata (id, key, string_value) VALUES (?, 'chroma:document', ?)",
                (idx, doc),
            )
        con.commit()
    finally:
        con.close()


def test_readiness_probe_palace_readable_uses_sqlite_without_chromabackend(
    tmp_path, monkeypatch
):
    from harness import readiness
    import mempalace.backends.chroma as mc

    pal = tmp_path / "palace"
    _create_sqlite_palace(
        pal,
        [("d1", "First memory"), ("d2", "Second memory"), ("d3", "Third memory")],
    )

    def _forbid_get_collection(*_a, **_kw):
        raise AssertionError(
            "_probe_palace_readable must not call ChromaBackend.get_collection"
        )

    monkeypatch.setattr(mc.ChromaBackend, "get_collection", _forbid_get_collection)
    assert readiness._probe_palace_readable(str(pal)) == 3


def test_workspace_live_counts_drawers_via_sqlite_without_chromabackend(
    tmp_path, monkeypatch
):
    from harness.workspace_live import build_live_workspace_state
    import mempalace.backends.chroma as mc

    pal = tmp_path / "palace"
    _create_sqlite_palace(
        pal,
        [("d1", "Memory one"), ("d2", "Memory two"), ("d3", "Memory three"), ("d4", "Memory four")],
    )

    def _forbid_get_collection(*_a, **_kw):
        raise AssertionError(
            "workspace_live must not call ChromaBackend.get_collection"
        )

    monkeypatch.setattr(mc.ChromaBackend, "get_collection", _forbid_get_collection)
    state = build_live_workspace_state(tmp_path)
    assert "Memory (4 drawers)" in json.dumps(state["context_cards"])


def test_boot_noise_purge_skips_chromabackend_and_copytree_when_sqlite_has_no_noise(
    tmp_path, monkeypatch
):
    import shutil
    from harness import palace
    import mempalace.backends.chroma as mc

    data = tmp_path / "data"
    pal = data / "palace"
    _create_sqlite_palace(
        pal,
        [("w1", "Clean drawer one"), ("w2", "Clean drawer two")],
    )
    monkeypatch.setattr(palace, "_palace_path", lambda: str(pal))
    monkeypatch.setattr(palace, "_archive_root", lambda: data / "archive")

    def _forbid_get_collection(*_a, **_kw):
        raise AssertionError(
            "boot_noise_purge must not open ChromaBackend when SQLite has 0 noise docs"
        )

    def _forbid_copytree(*_a, **_kw):
        raise AssertionError(
            "boot_noise_purge must not copytree palace when SQLite has 0 noise docs"
        )

    monkeypatch.setattr(mc.ChromaBackend, "get_collection", _forbid_get_collection)
    monkeypatch.setattr(shutil, "copytree", _forbid_copytree)

    t = palace.boot_noise_purge()
    t.join(timeout=15)

    receipt = data / "noise_purge.done"
    assert receipt.exists()
    payload = json.loads(receipt.read_text(encoding="utf-8"))
    assert payload["palace"] == {"before": 2, "after": 2, "deleted": 0}


def test_tray_check_update_runs_on_background_thread():
    src = (ROOT / "packaging" / "common" / "body_launch.py").read_text(encoding="utf-8")
    parts = src.split("def _check_update(icon, item):")
    assert len(parts) >= 3, "Expected _check_update in both run_tray_child and run_tray"
    for idx, part in enumerate(parts[1:], start=1):
        block = part.split("\n    def ", 1)[0]
        assert "threading.Thread" in block, (
            f"_check_update #{idx} must dispatch _perform_mind_update on a daemon Thread "
            f"so the Win32/tray message loop never blocks"
        )


def test_chat_html_replaces_uniform_nav_and_command_button_with_maya_sidebar_in_chromium():
    chat_tpl = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    assert 'id="aeUniformNav"' not in chat_tpl
    assert 'class="ae-chev"' not in chat_tpl
    assert 'id="mayaSidebar"' in chat_tpl

    html = Template(chat_tpl).render(body_version="1.28.86-mind", shell_version="")
    errors: list[str] = []

    def route(r):
        path = _assets.path_of(r)
        if _assets.serve(r, path):
            return
        if path in ("/", "/chat"):
            return r.fulfill(status=200, content_type="text/html", body=html)
        return r.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True}))

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/*", route)
            page.goto("http://body.test/chat")
            page.wait_for_timeout(250)

            sidebar = page.locator("#mayaSidebar")
            assert sidebar.is_visible()
            doors = page.locator("#mayaSidebar [data-door]").count()
            assert doors >= 6, f"Expected 6 MAYA doors in #mayaSidebar, got {doors}"
            assert errors == []
        finally:
            browser.close()
