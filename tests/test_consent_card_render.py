"""THE CONSENT CARD'S FACE — the render half of the drone kit.

SPEC_drone_kit.md §5 rules the card: the title with its size in MB, the body
the human reads, Allow / Deny. §10 asserts "The Tower/Edge consent card ships
in the Mind's tower templates."

MEASURED 2026-11-08 (before this cut), all three defects at source:
  (a) harness/edge.py::approval_view() built pending rows as
      [{"id": ..., "command": ...}] — kind/title/body/size_bytes were DROPPED
      before the Edge widget could ever see them;
  (b) tower/templates/chat.html had zero references to size_bytes and no
      kind === 'consent' branch — the card rendered as an ordinary command card;
  (c) tower/edge_widget/index.html had no consent branch either.

These tests are the contract for the fix. The ordinary gate must be untouched:
a red-tier command card still shows its command and its Allow / Deny.

The widget half is exercised through node (the same instrument the pills tests
use), because the widget ships as a single static index.html with no bundler.
"""
import json
import re
import subprocess
from pathlib import Path

import pytest

from harness import drone_kit as dk
from harness import edge, ui_approval

ROOT = Path(__file__).resolve().parents[1]
WIDGET = (ROOT / "tower" / "edge_widget" / "index.html").read_text(encoding="utf-8")
PINS = json.loads((ROOT / "harness" / "runtime_pins.json").read_text(encoding="utf-8"))

# The exact card this body would show (linux-aarch64): title, body, size.
CARD = dk.card(PINS, "linux-aarch64")


# ── (a) the backend: the card must survive approval_view ─────────────────


def _pending_row(**card):
    """Drive a real consent gate and capture the row the Edge reads."""
    out = {}

    async def emit(**ev):
        if ev.get("type") == "approval_request":
            out["rows"] = edge.approval_view()[0]
            out["ev"] = ev
            ui_approval.resolve(ev["approval_id"], False)

    import asyncio
    # The real caller (tower/app.py::_ask_drone_consent) passes the card's
    # one-line command alongside the body — model that, not a bare call.
    asyncio.run(ui_approval.ask_consent(card["title"], card["body"],
                                        card["size_bytes"], emit=emit,
                                        command=card["command"]))
    return out


def test_approval_view_carries_the_consent_card():
    """The Edge must RECEIVE kind/title/body/size_bytes (defect (a))."""
    out = _pending_row(**CARD)
    row = out["rows"][-1]
    assert row["id"] == out["ev"]["approval_id"]
    assert row["kind"] == "consent"
    assert row["title"] == CARD["title"]
    assert row["body"] == CARD["body"]
    assert row["size_bytes"] == CARD["size_bytes"]


def test_approval_view_still_carries_the_command_for_surfaces_that_only_show_text():
    """Discord and the console read `command`; it must never be dropped."""
    out = _pending_row(**CARD)
    row = out["rows"][-1]
    assert row["command"] == CARD["command"]
    assert "Without Playwright the drone cannot see" in row["command"]


def test_ordinary_gates_are_unchanged_by_the_consent_branch():
    """A red-tier command card stays exactly as it was: id + command, no kind."""
    out = {}

    async def emit(**ev):
        if ev.get("type") == "approval_request":
            out["rows"] = edge.approval_view()[0]
            out["id"] = ev["approval_id"]
            ui_approval.resolve(ev["approval_id"], True)

    import asyncio
    asyncio.run(ui_approval.request_approval_outcome("git push --force", "red", emit))
    row = out["rows"][-1]
    assert row["id"] == out["id"] and row["command"] == "git push --force"
    assert row.get("kind") != "consent"
    assert "title" not in row and "body" not in row


def test_the_mb_figure_is_computed_from_the_pins_not_hard_coded():
    """The card's number must move with the pins (SPEC §5).

    ``harness.drone_kit.MB`` is DECIMAL (1_000_000) — the download-size
    convention a user reads on a store page. Read from the module, never
    re-derived here: my first draft of this test asserted MiB and failed
    against correct code (a wrong instrument, not a wrong subject).
    """
    import math
    mb = math.ceil(CARD["size_bytes"] / dk.MB)
    assert str(mb) in CARD["title"]
    assert str(mb) in CARD["body"]


def test_the_why_sentence_is_verbatim_in_the_body():
    assert "Without Playwright the drone cannot see" in CARD["body"]
    assert "cannot open a web page, take a screenshot" in CARD["body"]


# ── (b) the Tower chat page ───────────────────────────────────────────────


def _chat():
    return (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")


def test_tower_branches_on_kind_consent():
    html = _chat()
    assert re.search(r"kind\s*===\s*['\"]consent['\"]", html), \
        "chat.html never branches on kind === 'consent'"


def test_tower_renders_the_title_body_and_size():
    html = _chat()
    assert "size_bytes" in html, "chat.html cannot show the payload size"
    assert "consent" in html.lower()


def test_tower_escapes_the_card_text():
    """The body is program text from pins — it must not become markup."""
    html = _chat()
    m = re.search(r"function esc\(s\)", html)
    assert m, "esc() vanished — the card would render unescaped"


# ── (c) the Edge widget ───────────────────────────────────────────────────


def _widget_fn(name):
    """Pull one function out of the widget's single static script."""
    start = WIDGET.find(f"function {name}(")
    assert start != -1, f"{name}() not found in the widget"
    i = WIDGET.find("{", start)
    depth = 0
    for j in range(i, len(WIDGET)):
        if WIDGET[j] == "{":
            depth += 1
        elif WIDGET[j] == "}":
            depth -= 1
            if depth == 0:
                return WIDGET[start:j + 1]
    raise AssertionError(f"unbalanced braces in {name}()")


def _node(src):
    out = subprocess.run(["node", "-e", src], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return out.stdout


def test_widget_renders_a_consent_card_from_the_row():
    """A consent row reaches the widget as a card with title, body and size."""
    src = (
        "function escapeHtml(s){return String(s==null?'':s).replace(/&/g,'&amp;')"
        ".replace(/</g,'&lt;').replace(/>/g,'&gt;');}\n"
        + _widget_fn("formatKitSize") + "\n"
        + _widget_fn("approvalActionsHtml") + "\n"
        + _widget_fn("consentCardHtml") + "\n"
        + _widget_fn("renderConsent")
        + "\nconsole.log(renderConsent('abc', "
        + json.dumps({"id": "abc", "kind": "consent",
                      "title": CARD["title"], "body": CARD["body"],
                      "size_bytes": CARD["size_bytes"]}) + "));\n"
    )
    html = _node(src)
    assert CARD["title"] in html
    assert "Without Playwright the drone cannot see" in html
    assert "352" in html or str(CARD["size_bytes"]) in html
    assert 'onclick="resolveApproval(' in html


def test_widget_escapes_a_hostile_body():
    """A body carrying markup must arrive escaped (the pins are ours, but)."""
    src = (
        "function escapeHtml(s){return String(s==null?'':s).replace(/&/g,'&amp;')"
        ".replace(/</g,'&lt;').replace(/>/g,'&gt;');}\n"
        + _widget_fn("formatKitSize") + "\n"
        + _widget_fn("consentCardHtml")
        + "\nconsole.log(consentCardHtml("
        + json.dumps({"id": "abc", "kind": "consent", "title": "<img src=x onerror=1>",
                      "body": "<script>alert(1)</script>", "size_bytes": 1}) + "));\n"
    )
    html = _node(src)
    assert "<script>" not in html and "<img" not in html
    assert "&lt;script&gt;" in html


def test_widget_drops_the_card_when_the_title_is_missing():
    """A malformed consent row must not render an empty card."""
    src = (
        "function escapeHtml(s){return String(s==null?'':s).replace(/&/g,'&amp;')"
        ".replace(/</g,'&lt;').replace(/>/g,'&gt;');}\n"
        + _widget_fn("formatKitSize") + "\n"
        + _widget_fn("consentCardHtml")
        + "\nconsole.log(consentCardHtml({id:'a',kind:'consent'})===null?'null':'rendered');\n"
    )
    assert _node(src).strip() == "null"


def test_widget_still_renders_an_ordinary_command_card():
    """The consent branch must not swallow the command card."""
    fn = _widget_fn("renderApproval")
    actions = _widget_fn("approvalActionsHtml")
    assert "command" in fn and "approvalActionsHtml" in fn
    assert "resolveApproval" in actions


def test_widget_branches_on_kind():
    assert re.search(r"kind\s*===\s*['\"]consent['\"]", WIDGET), \
        "the widget never branches on kind === 'consent'"


def test_widget_dispatches_a_consent_row_to_the_consent_card():
    """The DISPATCH, not just the branch text: syncApprovals -> renderApproval
    -> renderConsent must happen for a consent row and NOT for a command row.

    A string match would pass even if the call site never passed the row.
    """
    src = (
        "let calls = [];\n"
        "function renderConsent(id, row){ calls.push(['consent', id, row.kind]); }\n"
        # A minimal DOM so the ordinary path can run its body without a browser:
        # the point of this test is WHICH branch is taken, not what it paints.
        "const _el = {classList:{add(){},toggle(){},contains(){return false},remove(){}},\n"
        "  setAttribute(){}, querySelector(){return {textContent:'',style:{},classList:{toggle(){}}};},\n"
        "  querySelectorAll(){return [];}, appendChild(){}, innerHTML:''};\n"
        "const document = {getElementById(){return null;}, createElement(){return _el;}};\n"
        "const $msgs = {appendChild(){}, set scrollTop(v){}, get scrollTop(){return 0}};\n"
        "const renderedApprovals = new Set();\n"
        "function panelVisible(){ return false; }\n"
        "function closeOverlaysForApproval(){}\n"
        "function escapeHtml(s){return String(s==null?'':s);}\n"
        "function apiFetch(){ return Promise.resolve(); }\n"
        "const ackedApprovals = new Set();\n"
        + _widget_fn("approvalActionsHtml") + "\n"
        + _widget_fn("renderApproval") + "\n"
        + _widget_fn("syncApprovals") + "\n"
        "syncApprovals([{id:'1',kind:'consent',title:'t',body:'b',size_bytes:1,command:'c'}],[]);\n"
        "syncApprovals([{id:'2',command:'git push'}],[]);\n"
        "console.log(JSON.stringify(calls));\n"
    )
    got = json.loads(_node(src))
    assert got == [["consent", "1", "consent"]], got


# ── the pins the card draws from ─────────────────────────────────────────


def test_every_pinned_platform_can_produce_a_card():
    """No platform may crash the card builder (the unavailable lines included)."""
    for key in PINS["kit"]:
        c = dk.card(PINS, key)
        assert c["title"].startswith("Download the drone kit")
        assert c["size_bytes"] > 0
        assert c["command"].strip()
