"""Acceptance tests for whole-app livery color authority, 60+ randomized
working-signal phrases, and the future visual/animation renderer hook.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from harness.livery_picker import DEFAULT_SKIN, TOKEN_KEYS, LiveryPickerStore, _contrast_ratio

ROOT = Path(__file__).resolve().parents[1]
CHAT_HTML = ROOT / "tower" / "templates" / "chat.html"
UNIFORM_CSS = ROOT / "tower" / "static" / "aedelgard-uniform.css"
CHAT_CSS = ROOT / "tower" / "static" / "aedelgard-chat.css"
STYLE_CSS = ROOT / "tower" / "static" / "style.css"
WORKING_JS = ROOT / "tower" / "static" / "signal-working.js"

SEMANTIC_TOKENS = ("--ok", "--ok-rgb", "--warn", "--warn-rgb", "--bad", "--bad-rgb")

# Hardcoded warm-gold / taupe / green / red literals that previously bypassed liveries
LEAKED_LITERALS = (
    r"#cbb78f\b",
    r"#cba968\b",
    r"#e8c987\b",
    r"#d8b46a\b",
    r"#7e7567\b",
    r"#9fd29a\b",
    r"#7aad7a\b",
    r"#d98a8a\b",
    r"#e9a596\b",
    r"rgba\(\s*20\s*,\s*17\s*,\s*13\s*,",
    r"rgba\(\s*216\s*,\s*180\s*,\s*106\s*,",
    r"rgba\(\s*122\s*,\s*173\s*,\s*122\s*,",
    r"rgba\(\s*159\s*,\s*210\s*,\s*154\s*,",
    r"rgba\(\s*217\s*,\s*138\s*,\s*138\s*,",
)


def _extract_style_blocks(html_text: str) -> str:
    return "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html_text, flags=re.S | re.I))


def _strip_root_block(css_text: str) -> str:
    return re.sub(r":root\s*\{[^}]*\}", "", css_text, count=1, flags=re.S)


def _find_leaked_colors(css_text: str) -> list[tuple[int, str]]:
    hits: list[tuple[int, str]] = []
    for idx, line in enumerate(css_text.splitlines(), 1):
        if "livery-exempt" in line:
            continue
        for pat in LEAKED_LITERALS:
            for m in re.finditer(pat, line, flags=re.I):
                hits.append((idx, m.group(0)))
    return hits


# ── 1. Whole-app livery semantic tokens & zero leaked literals ──────────────


def test_livery_picker_declares_semantic_status_tokens_for_all_skins():
    """Every built-in livery declares --ok/--warn/--bad and their -rgb twins."""
    for tok in SEMANTIC_TOKENS:
        assert tok in TOKEN_KEYS, f"missing semantic token {tok} from TOKEN_KEYS"

    store = LiveryPickerStore("unused")
    for skin in store.list_skins():
        for base in ("--ok", "--warn", "--bad"):
            hx = skin[base]
            rgb = skin[f"{base}-rgb"]
            r, g, b = (int(hx[i : i + 2], 16) for i in (1, 3, 5))
            assert rgb == f"{r},{g},{b}", f"{skin['id']} {base}-rgb mismatch"
            assert _contrast_ratio(hx, skin["--bg"]) >= 4.5, (
                f"{skin['id']} {base} fails WCAG AA contrast on --bg"
            )

    # Default skin tokens must match :root in aedelgard-uniform.css
    css = UNIFORM_CSS.read_text(encoding="utf-8")
    root_block = css[css.index(":root") : css.index("}", css.index(":root")) + 1]
    default_tokens = store.tokens(DEFAULT_SKIN)
    for tok in SEMANTIC_TOKENS:
        assert f"{tok}: {default_tokens[tok]}" in root_block or (
            f"{tok}:{default_tokens[tok]}" in root_block
        ), f"aedelgard-uniform.css :root missing {tok}: {default_tokens[tok]}"


def test_chat_html_style_has_no_hardcoded_livery_color_leaks():
    """chat.html <style> routes bubbles, waymarks, tools, and status through livery tokens."""
    style = _extract_style_blocks(CHAT_HTML.read_text(encoding="utf-8"))
    leaks = _find_leaked_colors(style)
    assert leaks == [], f"hardcoded color leaks in chat.html <style>: {leaks[:12]}"
    # .bubble specifically must use livery vars
    m = re.search(r"\.bubble\s*\{([^}]+)\}", style)
    assert m, ".bubble rule missing from chat.html"
    bubble_css = m.group(1)
    assert "var(--" in bubble_css
    assert "#cbb78f" not in bubble_css
    assert "rgba(20,17,13" not in bubble_css


def test_shared_stylesheets_have_no_hardcoded_livery_color_leaks():
    """aedelgard-chat.css and non-:root aedelgard-uniform.css use livery tokens only."""
    for path in (CHAT_CSS, UNIFORM_CSS):
        text = path.read_text(encoding="utf-8")
        body = _strip_root_block(text) if path == UNIFORM_CSS else text
        leaks = _find_leaked_colors(body)
        assert leaks == [], f"hardcoded color leaks in {path.name}: {leaks[:12]}"

    style_text = STYLE_CSS.read_text(encoding="utf-8")
    assert "var(--amber" in style_text or "var(--bg" in style_text


# ── 2. Randomized working signals (>= 60 variants) & animation hook ────────


def test_working_signal_module_exists_and_is_wired_in_chat_html():
    """signal-working.js is loaded by chat.html and handles both weave and quiet bubbles."""
    assert WORKING_JS.exists(), "tower/static/signal-working.js missing"
    html = CHAT_HTML.read_text(encoding="utf-8")
    assert "/static/signal-working.js" in html
    assert "AedelgardWorkingSignal" in html


def test_working_signal_has_at_least_60_unique_phrases_and_hook_api():
    """signal-working.js exposes >= 60 distinct phrases, randomization, and renderer/media hooks."""
    src = WORKING_JS.read_text(encoding="utf-8")
    for api in (
        "AedelgardWorkingSignal",
        "getPhrases",
        "addPhrases",
        "setRenderer",
        "setMedia",
        "clearRenderer",
        "aedelgard:working-signal",
    ):
        assert api in src, f"missing API symbol {api} in signal-working.js"

    node = shutil.which("node")
    if node:
        harness_js = r"""
const fs = require('fs');
const vm = require('vm');

class FakeEl {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.className = '';
    this.dataset = {};
    this.attrs = {};
    this.children = [];
    this._text = '';
    this.style = {};
  }
  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return this._text || this.children.map(c => c.textContent).join(''); }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  appendChild(c) { this.children.push(c); return c; }
  replaceChildren(...nodes) { this.children = nodes; this._text = ''; }
}

const events = [];
const sandbox = {
  window: {},
  document: {
    createElement: (tag) => new FakeEl(tag),
    dispatchEvent: (ev) => events.push(ev),
    documentElement: { getAttribute: () => 'starlight-silver' },
  },
  CustomEvent: class CustomEvent {
    constructor(type, init) { this.type = type; this.detail = init && init.detail; }
  },
  Math,
  Date,
  console,
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;

const code = fs.readFileSync(process.argv[1], 'utf8');
vm.runInNewContext(code, sandbox);

const api = sandbox.window.AedelgardWorkingSignal;
const phrases = api.getPhrases();
const unique = new Set(phrases.map(p => String(p).trim().toLowerCase()).filter(Boolean));

// Verify non-repeating randomization across 25 draws
let repeats = 0;
let prev = null;
const drawn = new Set();
for (let i = 0; i < 25; i++) {
  const p = api.pickPhrase();
  if (p === prev) repeats++;
  prev = p;
  drawn.add(p);
}

// Verify default bubble rendering
let lastBubble = new FakeEl('div');
const fakeBubble = (text, cls, opts) => {
  lastBubble = new FakeEl('div');
  lastBubble.textContent = text;
  return lastBubble;
};
api.show(fakeBubble, { kind: 'weave', elapsed_s: 125, id: 'weave', ttl: 0 });
const defaultText = lastBubble.textContent;

// Verify custom renderer hook
let customCalled = null;
api.setRenderer((el, state) => {
  customCalled = state;
  const span = sandbox.document.createElement('span');
  span.textContent = 'CUSTOM:' + state.elapsed_text;
  el.replaceChildren(span);
  return true;
});
api.show(fakeBubble, { kind: 'weave', elapsed_s: 75, id: 'weave', ttl: 0 });
const customText = lastBubble.textContent;

// Verify setMedia hook (GIF / image)
api.setMedia({ type: 'gif', src: '/static/spinner.gif', alt: 'working', showElapsed: true });
api.show(fakeBubble, { kind: 'weave', elapsed_s: 42, id: 'weave', ttl: 0 });
const mediaHasImg = lastBubble.children.some(
  c => c.tagName === 'IMG' || (c.children && c.children.some(x => x.tagName === 'IMG'))
);

api.clearRenderer();

console.log(JSON.stringify({
  count: phrases.length,
  uniqueCount: unique.size,
  repeats,
  drawnUnique: drawn.size,
  defaultText,
  customKind: customCalled && customCalled.kind,
  customText,
  mediaHasImg,
  eventCount: events.length,
}));
"""
        proc = subprocess.run(
            [node, "-e", harness_js, str(WORKING_JS)],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
        res = json.loads(proc.stdout.strip())
        assert res["uniqueCount"] >= 60, f"expected >= 60 unique phrases, got {res['uniqueCount']}"
        assert res["repeats"] == 0, "pickPhrase repeated consecutive phrase"
        assert res["drawnUnique"] >= 5, "pickPhrase does not appear randomized"
        assert "2m 5s" in res["defaultText"], f"elapsed missing from defaultText: {res['defaultText']}"
        assert res["customKind"] == "weave"
        assert res["customText"] == "CUSTOM:1m 15s"
        assert res["mediaHasImg"] is True
        assert res["eventCount"] >= 3
    else:
        # Fallback if node is unavailable: count quoted phrases inside PHRASES array
        m = re.search(r"PHRASES\s*=\s*\[(.*?)\];", src, flags=re.S)
        assert m, "PHRASES array not found"
        items = re.findall(r"['\"]([^'\"]{4,})['\"]", m.group(1))
        assert len(set(items)) >= 60
