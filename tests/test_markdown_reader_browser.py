"""THE MARKDOWN READER on /chat (tower/static/signal-markdown.js), in real Chromium.

A chat link or code span naming a .md file opens the reader instead of raw text;
it copies, downloads and edits; a save sends the sha it was edited from; a sealed
note goes to Mission when Mission can show it. Invented data only."""
from __future__ import annotations

import json

from _fidelity import DRONE, LEVEL, MODEL, TS
from _tower_page import open_page

SCRIPTS = ["signal-bar.js", "signal-markdown.js"]
REPLY = ("I wrote the plan: [the plan](/api/artifact?path=memory/reports/plan.md). "
         "The brief is sealed: [brief](/api/artifact?path=notarized/general/brief.md). "
         "The draft sits at `memory/reports/draft.md`, the raw bytes are "
         "[here](/api/artifact?path=memory/reports/plan.md&download=1).")
PLAN = ("# Plan\n\nThree steps, **in order**:\n\n1. Read the notes\n2. Write the brief\n3. Seal it\n\n"
        "- [x] notes gathered\n- [ ] brief written\n\n> [!note] Kept short\n> One page at most.\n\n"
        "| Step | Owner |\n|---|---|\n| read | mind |\n| seal | person |\n\n"
        "See [the draft](draft.md) and <script>alert(1)</script> stays text.\n")
FILES = {
    "memory/reports/plan.md": {"text": PLAN, "writable": True, "sealed": False},
    "memory/reports/draft.md": {"text": "# Draft\n\nnot yet.\n", "writable": True, "sealed": False},
    "notarized/general/brief.md": {"text": "# Brief\n", "writable": False, "sealed": True},
}
SAVES = []


def _markdown(args, method="GET"):
    if method == "POST":
        return {"ok": True, "sha": "sha-2", "backup": "memory/md_backups/20261215T160000Z/memory/reports/plan.md"}
    path = args.get("path", "")
    f = FILES.get(path)
    if not f:
        return {"ok": False, "error": "no such file"}
    return {"ok": True, "path": path, "name": path.split("/")[-1], "sha": "sha-1", **f}


API = {
    "/api/history": {"history": [
        {"role": "user", "origin": "user", "text": "Where is the plan?", "ts": TS, "id": "j1"},
        {"role": "assistant", "origin": "mind", "text": REPLY, "display_body": REPLY, "ts": TS, "id": "j2", "turn": "t-1"},
    ]},
    "/api/model": MODEL, "/api/drone": DRONE, "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
    "/api/thinking/level": LEVEL, "/api/thinking": {"on": True}, "/api/chat/active": {"alive": False},
    "/api/approvals": {"pending": [], "closed": []}, "/api/cascade/summary": {"counts": {}},
    "/api/next-ui/livery": {"skins": [], "active": "obsidian-gold", "tokens": {}},
    "/api/markdown": _markdown,
}
INIT = ("window.EventSource=class{constructor(u){this.url=u;this.readyState=1;}close(){}};"
        "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;")
READ = """(() => { const p = document.querySelector('.aemd-panel'); if (!p) return null;
  return {name: p.querySelector('.aemd-name').textContent, path: (p.querySelector('.aemd-path') || {}).textContent,
          h1: (p.querySelector('.aemd-view h1') || {}).textContent, items: p.querySelectorAll('.aemd-view ol li').length,
          tasks: [...p.querySelectorAll('.aemd-task-check')].map(c => c.checked), table: p.querySelectorAll('.aemd-table td').length,
          callout: !!p.querySelector('.aemd-callout'), foot: p.querySelector('.aemd-foot').offsetHeight, scripts: p.querySelectorAll('script').length,
          edit: {disabled: p.querySelector('.aemd-actions .aemd-btn:nth-child(3)').disabled,
                 title: p.querySelector('.aemd-actions .aemd-btn:nth-child(3)').title},
          note: p.querySelector('.aemd-note').hidden ? '' : p.querySelector('.aemd-note').textContent}; })()"""


def _run(fn, init=""):
    def wrapped(page):
        page.wait_for_selector(".msg.assistant a[href*='plan.md']")
        return fn(page)
    return open_page("chat.html", "/", wrapped, api=API, viewport=(1280, 900), init_script=INIT + init,
                     ctx={"body_version": "t", "shell_version": "", "signal_scripts": SCRIPTS})


def _btn(page, label):
    page.locator(".aemd-panel .aemd-btn", has_text=label).first.click()


def test_a_markdown_link_opens_the_reader_rendered_and_safe():
    def fn(page):
        page.locator(".msg.assistant a", has_text="the plan").click()
        page.wait_for_selector(".aemd-panel .aemd-view h1")
        out = page.evaluate(READ)
        page.keyboard.press("Escape")
        return out, page.evaluate("!!document.querySelector('.aemd-panel')"), len(page.context.pages)
    (doc, still_open, tabs), errors, calls = _run(fn)
    assert errors == []
    assert doc["name"] == "plan.md" and doc["path"] == "memory/reports/plan.md" and doc["h1"] == "Plan"
    assert doc["items"] == 3 and doc["tasks"] == [True, False] and doc["table"] == 4 and doc["callout"]
    assert doc["scripts"] == 0 and doc["edit"]["disabled"] is False and doc["foot"] == 0    # Save shows only while editing
    assert still_open is False and tabs == 1                       # no raw-text tab opened
    assert ("GET", "/api/markdown") in calls


def test_a_code_span_path_and_a_relative_link_open_too():
    def fn(page):
        page.locator(".msg.assistant code.aemd-pathcode", has_text="draft.md").click()
        page.wait_for_selector(".aemd-panel .aemd-view h1")
        first = page.evaluate(READ)
        page.keyboard.press("Escape")
        page.locator(".msg.assistant a", has_text="the plan").click()
        page.wait_for_selector(".aemd-panel .aemd-view h1")
        page.locator(".aemd-view a", has_text="the draft").click()
        page.wait_for_function("document.querySelector('.aemd-name').textContent === 'draft.md'")
        return first, page.evaluate(READ)
    (first, second), errors, _ = _run(fn)
    assert errors == []
    assert first["path"] == "memory/reports/draft.md" and first["h1"] == "Draft"
    assert second["path"] == "memory/reports/draft.md"


def test_a_download_link_keeps_the_browser_behaviour():
    def fn(page):
        return page.evaluate("""AeMarkdown.markdownTarget('/api/artifact?path=memory/reports/plan.md&download=1')""")
    got, errors, _ = _run(fn)
    assert errors == [] and got == ""


def test_edit_saves_with_the_sha_it_was_edited_from():
    def fn(page):
        posted = []
        page.on("request", lambda r: posted.append(r.post_data) if r.method == "POST" and "/api/markdown" in r.url else None)
        page.locator(".msg.assistant a", has_text="the plan").click()
        page.wait_for_selector(".aemd-panel .aemd-view h1")
        _btn(page, "Edit")
        page.fill(".aemd-editor", "# Plan v2\n\nshorter.\n")
        page.wait_for_function("(document.querySelector('.aemd-view h1') || {}).textContent === 'Plan v2'")
        _btn(page, "Save")
        page.wait_for_function("document.querySelector('.aemd-note').textContent.indexOf('Saved') === 0")
        out = posted, page.evaluate(READ), page.evaluate("document.querySelector('.aemd-editor').hidden")
        page.keyboard.press("Escape")                  # focus fell to <body> with the Save button
        return out + (page.evaluate("!!document.querySelector('.aemd-panel')"),)
    (posted, doc, editor_hidden, still_open), errors, _ = _run(fn)
    assert still_open is False
    assert errors == []
    assert json.loads(posted[0]) == {"path": "memory/reports/plan.md", "text": "# Plan v2\n\nshorter.\n", "sha": "sha-1"}
    assert editor_hidden and doc["h1"] == "Plan v2" and "md_backups" in doc["note"]


def test_closing_with_unsaved_edits_asks_first():
    def fn(page):
        asked = []
        page.on("dialog", lambda d: (asked.append(d.message), d.dismiss()))
        page.locator(".msg.assistant a", has_text="the plan").click()
        page.wait_for_selector(".aemd-panel .aemd-view h1")
        _btn(page, "Edit")
        page.fill(".aemd-editor", "changed")
        _btn(page, "Close")
        return asked, page.evaluate("!!document.querySelector('.aemd-panel')")
    (asked, still_open), errors, _ = _run(fn)
    assert errors == [] and asked == ["Close and discard your edits?"] and still_open


def test_copy_puts_the_source_on_the_clipboard():
    def fn(page):
        page.locator(".msg.assistant a", has_text="the plan").click()
        page.wait_for_selector(".aemd-panel .aemd-view h1")
        # http off-host is not a secure context: the reader falls back to execCommand
        page.evaluate("window.__copied=null; document.execCommand=(c)=>{window.__copied=document.activeElement.value;return c==='copy';}")
        _btn(page, "Copy")
        page.wait_for_function("window.__copied !== null")
        return page.evaluate("window.__copied"), page.evaluate(READ)["note"]
    (copied, note), errors, _ = _run(fn)
    assert errors == [] and copied == PLAN and note == "Copied."


def test_a_sealed_note_opens_in_mission_when_mission_can_show_it():
    def fn(page):
        page.locator(".msg.assistant a", has_text="brief").click()
        page.wait_for_function("window.__opened.length === 1")
        return page.evaluate("window.__opened"), page.evaluate("!!document.querySelector('.aemd-panel')")
    (opened, panel), errors, _ = _run(fn, init="window.__opened=[];window.AeNotarize={open:function(id){window.__opened.push(id);}};")
    assert errors == [] and opened == ["notarized/general/brief.md"] and panel is False


def test_without_mission_a_sealed_note_reads_here_read_only():
    def fn(page):
        page.locator(".msg.assistant a", has_text="brief").click()
        page.wait_for_selector(".aemd-panel .aemd-view h1")
        return page.evaluate(READ)
    doc, errors, _ = _run(fn)
    assert errors == [] and doc["h1"] == "Brief"
    assert doc["edit"]["disabled"] is True and "seal" in doc["edit"]["title"]


def test_render_builds_into_the_given_element_for_other_pages():
    def fn(page):
        return page.evaluate("""(() => { const box = document.createElement('div'); const hits = [];
          AeMarkdown.render('See [[general/brief|the brief]] and [x](javascript:alert(1)) <img src=x onerror=alert(1)>', box,
                            {onWikilink: t => hits.push(t)});
          box.querySelector('.aemd-wikilink').click();
          return {hits, links: box.querySelectorAll('a').length, imgs: box.querySelectorAll('img').length, text: box.textContent}; })()""")
    out, errors, _ = _run(fn)
    assert errors == [] and out["hits"] == ["general/brief"]
    assert out["links"] == 0 and out["imgs"] == 0 and "<img src=x onerror=alert(1)>" in out["text"]
