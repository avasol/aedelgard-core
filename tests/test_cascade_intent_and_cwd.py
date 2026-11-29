"""Acceptance tests for run_shell UTF-8/sticky-cwd contract, valid JSON tool_start
previews (>300 chars), and intentOf prefix stripping in tower/templates/chat.html."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from jinja2 import Template

import _assets

sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def test_run_shell_schema_advertises_utf8_and_sticky_working_dir():
    """run_shell schema must tell the model that PYTHONIOENCODING=utf-8 / PYTHONUTF8=1
    are pre-set and that working_dir persists across calls so it does not prepend
    redundant `cd /d ... && set PYTHONIOENCODING=utf-8&&` prefixes."""
    from harness.tools import TOOL_DEFINITIONS

    run_shell_def = next(t for t in TOOL_DEFINITIONS if t["name"] == "run_shell")
    combined = (
        run_shell_def.get("description", "")
        + " "
        + run_shell_def["input_schema"]["properties"]["working_dir"].get("description", "")
    )
    assert "PYTHONIOENCODING" in combined
    assert "sticky" in combined.lower() or "persist" in combined.lower()


def test_run_shell_sticky_working_dir_persists_per_conversation(tmp_path):
    """Setting working_dir on run_shell in a conversation persists to subsequent
    run_shell calls in the same conversation that omit working_dir, without bleeding
    into other conversations."""
    from harness.tools import execute_tool

    sub_a = tmp_path / "proj_a"
    sub_b = tmp_path / "proj_b"
    sub_a.mkdir()
    sub_b.mkdir()

    # First call sets working_dir explicitly on conv-sticky-1
    out1 = asyncio.run(
        execute_tool(
            "run_shell",
            {"command": "pwd", "working_dir": str(sub_a)},
            working_dir=str(sub_b),
            conversation="conv-sticky-1",
        )
    )
    assert str(sub_a) in out1.strip()

    # Second call omits working_dir in inputs; sticky cwd for conv-sticky-1 must win over fallback working_dir
    out2 = asyncio.run(
        execute_tool(
            "run_shell",
            {"command": "pwd"},
            working_dir=str(sub_b),
            conversation="conv-sticky-1",
        )
    )
    assert str(sub_a) in out2.strip()

    # Different conversation uses its own fallback working_dir
    out3 = asyncio.run(
        execute_tool(
            "run_shell",
            {"command": "pwd"},
            working_dir=str(sub_b),
            conversation="conv-sticky-2",
        )
    )
    assert str(sub_b) in out3.strip()


def test_agent_tool_input_preview_remains_valid_json_past_300_chars():
    """_tool_input_preview must return valid JSON even when a field (such as
    write_file content or a long run_shell command) exceeds 300 characters."""
    from harness.agent import _tool_input_preview

    big_write = {
        "path": r"C:\WORKFOLDER\_body\fixprobe.py",
        "content": "print('hello')\n" * 100,
    }
    raw_preview = _tool_input_preview(big_write)
    parsed = json.loads(raw_preview)
    assert parsed["path"] == r"C:\WORKFOLDER\_body\fixprobe.py"
    assert len(parsed["content"]) < len(big_write["content"])

    big_shell = {
        "command": "cd /d C:\\WORKFOLDER\\_body && set PYTHONIOENCODING=utf-8&& python -c \"" + ("x=1;" * 120) + "\"",
        "working_dir": r"C:\WORKFOLDER\_body",
    }
    raw_shell = _tool_input_preview(big_shell)
    parsed_shell = json.loads(raw_shell)
    assert parsed_shell["working_dir"] == r"C:\WORKFOLDER\_body"
    assert parsed_shell["command"].startswith("cd /d C:\\WORKFOLDER\\_body")


def test_browser_intent_of_strips_repeated_prefixes_and_handles_truncated_or_spill_inputs():
    """In tower/templates/chat.html, intentOf() must strip leading cd / set / export
    boilerplate and working_dir prefixes from run_shell commands, recover path/command
    from historically truncated JSON previews, and format spill_read calls."""
    html = Template((ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")).render(
        body_version="1.28.80-mind", shell_version="0.28.1"
    )

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path in ("/", "/chat"):
            return r.fulfill(content_type="text/html", body=html)
        return r.fulfill(content_type="application/json", body="{}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            page.route("**/*", route)
            page.goto("http://body.test/chat")

            res = page.evaluate(
                """() => {
                    const c1 = intentOf('run_shell', JSON.stringify({
                        command: 'cd /d C:\\\\WORKFOLDER\\\\_body && set PYTHONIOENCODING=utf-8&& python -m pytest tests/test_foo.py -q'
                    }));
                    const c2 = intentOf('run_shell', JSON.stringify({
                        command: 'set PYTHONIOENCODING=utf-8&& python C:\\\\WORKFOLDER\\\\_body\\\\fixprobe.py --verify'
                    }));
                    const c3 = intentOf('write_file', '{"path": "C:\\\\\\\\WORKFOLDER\\\\\\\\_body\\\\\\\\fixprobe.py", "content": "' + 'a'.repeat(400));
                    const c4 = intentOf('spill_read', JSON.stringify({
                        id: 'ac1158df300a', offset: 2000, length: 8000
                    }));
                    return { c1, c2, c3, c4 };
                }"""
            )
            assert res["c1"] == "Run python -m pytest tests/test_foo.py -q", f"Unexpected c1: {res['c1']}"
            assert res["c2"] == "Run python fixprobe.py --verify", f"Unexpected c2: {res['c2']}"
            assert res["c3"].startswith("Write ") and "fixprobe.py" in res["c3"], f"Unexpected c3: {res['c3']}"
            assert "ac1158df300a" in res["c4"] and "2000" in res["c4"], f"Unexpected c4: {res['c4']}"
        finally:
            browser.close()


def test_browser_every_harness_tool_gets_a_drawn_icon_and_a_readable_label():
    """Every tool the harness defines must render in the Tower's step rows with
    an inline SVG emblem (no OS emoji) and a human label, never the raw
    snake_case tool name. An extension's tool falls back to the plug emblem and
    its own name, spaced. A long path keeps its tail, where the file name is."""
    import re

    from harness.tools import TOOL_DEFINITIONS

    names = sorted({t["name"] for t in TOOL_DEFINITIONS})
    assert "journal_find" in names and "run_shell" in names
    html = Template((ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")).render(
        body_version="1.28.80-mind", shell_version="0.28.1"
    )

    def route(r):
        path = r.request.url.split("http://body.test")[-1].split("?")[0]
        if _assets.serve(r, path):
            return
        if path in ("/", "/chat"):
            return r.fulfill(content_type="text/html", body=html)
        return r.fulfill(content_type="application/json", body="{}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            page.route("**/*", route)
            page.goto("http://body.test/chat")
            res = page.evaluate(
                """(names) => {
                    const rows = {};
                    names.forEach(n => { rows[n] = { label: intentOf(n, '{}'), html: stepSummary(n, '{}', true) }; });
                    return {
                        rows,
                        ext: { label: intentOf('weather__get_forecast', '{}'), html: stepSummary('weather__get_forecast', '{}') },
                        mem: stepSummary('palace_search', JSON.stringify({query: 'tide tables'}), false, '9ms'),
                        journal: intentOf('journal_find', JSON.stringify({query: 'public export'})),
                        longPath: intentOf('read_file', JSON.stringify({path: '/opt/example/.local/share/aedelgard/notarized/open-source/decision.md'})),
                    };
                }""",
                names,
            )
        finally:
            browser.close()

    emoji = re.compile("[\U0001F000-\U0001FAFF☀-➿]")
    for name, row in res["rows"].items():
        assert row["label"] and row["label"] != name and "_" not in row["label"], f"{name}: raw label {row['label']!r}"
        assert '<svg class="st-ico"' in row["html"], f"{name}: no drawn icon"
        assert not emoji.search(row["html"]), f"{name}: emoji in {row['html']!r}"
        assert '<span class="spin">' in row["html"]
    assert res["ext"]["label"] == "weather · get forecast"
    assert '<svg class="st-ico"' in res["ext"]["html"] and "spin" not in res["ext"]["html"]
    assert 'class="st-mem"' in res["mem"] and 'data-ms="9ms"' in res["mem"]
    assert '<span class="st-verb">Search memory</span>' in res["mem"]
    assert '<span class="st-tgt">“tide tables”</span>' in res["mem"]
    assert res["journal"] == "Search journal “public export”"
    assert res["longPath"].startswith("Read …") and res["longPath"].endswith("decision.md")
