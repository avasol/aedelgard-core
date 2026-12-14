"""Regression test for the `/drone use ...` pendingMsg removal bug in chat.html.

In `tower/templates/chat.html`, `addMsg()` creates `<div class="msg"><div class="body">`
and returns the inner `.body` element — whose `parentNode` IS the `.msg` row.
Calling `pendingMsg.parentNode.removeChild(pendingMsg.closest('.msg') || pendingMsg)`
therefore invoked `msg.removeChild(msg)`, which throws `NotFoundError` in both the
`.then()` success handler and the `.catch()` error handler, leaving the
"Qualifying worker drone..." placeholder stuck on screen and swallowing the
qualification result.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CHAT_HTML = ROOT / "tower" / "templates" / "chat.html"


def _extract_run_command(html: str) -> str:
    """Extract the `function runCommand(name, args){ ... }` source from chat.html."""
    m = re.search(r"function runCommand\(name,\s*args\)\{", html)
    assert m, "runCommand(name, args) not found in tower/templates/chat.html"
    start = m.start()
    depth = 0
    in_str: str | None = None
    escaped = False
    i = html.index("{", start)
    while i < len(html):
        ch = html[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_str:
                in_str = None
        else:
            if ch in ("'", '"', "`"):
                in_str = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return html[start : i + 1]
        i += 1
    raise AssertionError("Unbalanced braces while extracting runCommand()")


def _run_in_node(run_command_src: str, scenario: str) -> dict:
    """Execute the real runCommand() JS against a strict DOM shim in Node."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available in PATH")

    harness_js = f"""
const errors = [];
process.on('unhandledRejection', (e) => {{
  errors.push('unhandledRejection:' + (e && e.message ? e.message : String(e)));
}});

class FakeEl {{
  constructor(tag, cls = '') {{
    this.tagName = tag.toUpperCase();
    this.className = cls;
    this.children = [];
    this.parentNode = null;
    this.innerHTML = '';
    this.textContent = '';
  }}
  appendChild(child) {{
    child.parentNode = this;
    this.children.push(child);
    return child;
  }}
  removeChild(child) {{
    const idx = this.children.indexOf(child);
    if (idx === -1) {{
      const err = new Error('The node to be removed is not a child of this node.');
      err.name = 'NotFoundError';
      throw err;
    }}
    this.children.splice(idx, 1);
    child.parentNode = null;
    return child;
  }}
  remove() {{
    if (this.parentNode) this.parentNode.removeChild(this);
  }}
  closest(sel) {{
    const want = sel.startsWith('.') ? sel.slice(1) : sel;
    let cur = this;
    while (cur) {{
      if (cur.className.split(/\\s+/).includes(want)) return cur;
      cur = cur.parentNode;
    }}
    return null;
  }}
}}

const $scroll = new FakeEl('div', 'scroll');
$scroll.scrollTop = 0;
$scroll.scrollHeight = 100;

function md(s) {{ return String(s || ''); }}

// Mirrors real chat.html addMsg(): appends <div class="msg role"><div class="body">
// to $scroll and returns the inner .body element (whose parentNode === .msg).
function addMsg(role, initialHtml) {{
  const m = new FakeEl('div', 'msg ' + role);
  const body = new FakeEl('div', 'body');
  body.innerHTML = initialHtml || '';
  m.appendChild(body);
  $scroll.appendChild(m);
  return body;
}}

const document = {{
  createElement: (tag) => new FakeEl(tag),
}};

function fetch() {{
  if ({json.dumps(scenario)} === 'ok') {{
    return Promise.resolve({{
      json: () => Promise.resolve({{ kind: 'text', text: 'Drone qualified.' }}),
    }});
  }}
  return Promise.reject(new Error('network down'));
}}

{run_command_src}

runCommand('drone', 'use nebius deepseek-ai/DeepSeek-V4.1-Flash-1017-fast');

setTimeout(() => {{
  const messages = $scroll.children.map((m) => ({{
    className: m.className,
    html: m.children[0] ? m.children[0].innerHTML : '',
  }}));
  console.log(JSON.stringify({{ errors, messages }}));
}}, 30);
"""
    proc = subprocess.run(
        [node, "-e", harness_js],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, f"node failed: {proc.stderr}"
    return json.loads(proc.stdout.strip())


def test_chat_html_has_no_self_removeChild_on_pending_msg():
    html = CHAT_HTML.read_text(encoding="utf-8")
    assert "pendingMsg.parentNode.removeChild(pendingMsg.closest('.msg')" not in html


def test_run_command_drone_use_clears_pending_msg_on_success():
    src = _extract_run_command(CHAT_HTML.read_text(encoding="utf-8"))
    out = _run_in_node(src, "ok")
    assert out["errors"] == [], f"unexpected JS errors: {out['errors']}"
    texts = [m["html"] for m in out["messages"]]
    assert not any("Qualifying worker drone" in t for t in texts), (
        f"pending placeholder was left behind: {texts}"
    )
    assert any("Drone qualified." in t for t in texts), (
        f"confirmation message missing: {texts}"
    )


def test_run_command_drone_use_clears_pending_msg_on_error():
    src = _extract_run_command(CHAT_HTML.read_text(encoding="utf-8"))
    out = _run_in_node(src, "err")
    assert out["errors"] == [], f"unexpected JS errors: {out['errors']}"
    texts = [m["html"] for m in out["messages"]]
    assert not any("Qualifying worker drone" in t for t in texts), (
        f"pending placeholder was left behind on error: {texts}"
    )
    assert any("Command failed: network down" in t for t in texts), (
        f"error message missing: {texts}"
    )
