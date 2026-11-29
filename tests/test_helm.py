"""THE HELM (v0.19.0) — instruments gathered where the pilot's hand rests.

The top bar keeps navigation only (anchor, status, compass, Tower, Clear);
the right panel grows a vertical tab rail — cache / brain / forge / shadow.
The status line owns the flexible middle of the bar so the thinking
indicator can grow without moving anything else (geometry, not min-width).

These tests guard the template's shape and the extended /api/model surface.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tower.app import create_tower  # noqa: E402

TEMPLATE = (Path(__file__).resolve().parent.parent
            / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")


def _keybar_slice() -> str:
    """The top bar's markup: from the keybar div to the stage div."""
    start = TEMPLATE.index('class="keybar"')
    end = TEMPLATE.index('class="stage"')
    return TEMPLATE[start:end]


def _helm_slice() -> str:
    """The right panel: the aside, whole."""
    start = TEMPLATE.index('<aside class="cachepanel"')
    end = TEMPLATE.index("</aside>", start)
    return TEMPLATE[start:end]


# ── the bar keeps navigation only ────────────────────────────────────────

def test_keybar_carries_no_instruments():
    bar = _keybar_slice()
    assert 'id="modelSel"' not in bar, "the model switcher must live in the Helm"
    assert 'id="shadowChip"' not in bar, "the shadow chip is retired — Helm pane now"
    for kept in ('id="compassDial"', 'id="status"'):
        assert kept in bar, f"navigation lost from the bar: {kept}"


def test_shadow_chip_is_fully_retired():
    assert "shadowChip" not in TEMPLATE


def test_status_owns_the_flexible_middle():
    """The geometry lock: status takes flex:1 so its text can grow without
    reflowing compass/Tower/Clear — the anti-layout-shift guarantee."""
    assert ".keybar .status{flex:1" in TEMPLATE


def test_quiet_shadow_dot_in_bar_hidden_by_default():
    bar = _keybar_slice()
    assert 'id="shadowDot"' in bar
    dot = bar[bar.index('id="shadowDot"'):]
    dot = dot[:dot.index(">")]
    assert 'display:none' in dot


# ── the Helm: rail + four panes ──────────────────────────────────────────

def test_helm_rail_has_four_tabs():
    helm = _helm_slice()
    assert 'id="helmRail"' in helm
    for tab in ('data-helm="cache"', 'data-helm="brain"',
                'data-helm="forge"', 'data-helm="shadow"'):
        assert tab in helm, f"missing rail tab: {tab}"


def test_helm_has_four_matching_panes():
    helm = _helm_slice()
    for pane in ('data-pane="cache"', 'data-pane="brain"',
                 'data-pane="forge"', 'data-pane="shadow"'):
        assert pane in helm, f"missing pane: {pane}"


def test_cache_pane_keeps_its_instruments():
    """The existing cache panel content survives the move, ids intact."""
    helm = _helm_slice()
    for el in ('id="mHit"', 'id="mReads"', 'id="mSaved"',
               'id="ctxFill"', 'id="liveDot"'):
        assert el in helm


def test_brain_picker_lives_in_the_top_bar():
    # v0.24.x THE HELMSMAN'S PILL (2026-08-01): the grouped
    # picker moved from the Helm pane to a top-right dropdown in the keybar,
    # to the far right of the compass heading. The Helm's brain pane keeps
    # the stats (provider, history, ladder). Supersedes the v0.21.34 pin.
    keybar = _keybar_slice()
    assert keybar.count('id="modelPicker"') == 1
    assert 'id="brainPill"' in keybar and 'id="brainDrop"' in keybar
    helm = _helm_slice()
    assert 'id="modelPicker"' not in helm  # moved out, deliberately
    for el in ('id="brProvider"', 'id="ladderWrap"', 'id="ladderList"',
               'id="brainBadge"'):
        assert el in helm


def test_key_state_is_legible_on_every_row():
    # "ensure we show whether or not you've added this key" — both states
    # get a visible glyph: 🔑 needed (amber) / 🗝 on file (green).
    assert "mp-key need" in TEMPLATE and "mp-key has" in TEMPLATE
    assert "key_present===false" in TEMPLATE and "key_present===true" in TEMPLATE


def test_forge_pane_is_the_ledger():
    helm = _helm_slice()
    for el in ('id="forgeList"', 'id="fgCount"', 'id="fgErr"',
               'id="forgeBadge"', 'id="forgeDot"'):
        assert el in helm
    # the ledger hooks ride the live cascade
    assert "forgeAdd(name,input);" in TEMPLATE
    assert "forgeClose(name,result);" in TEMPLATE


def test_shadow_pane_holds_the_thread():
    helm = _helm_slice()
    for el in ('id="shMode"', 'id="shAgo"', 'id="shRes"',
               'id="shToggle"', 'id="shPush"', 'id="shAbsent"'):
        assert el in helm


def test_helm_state_is_remembered():
    panel_js = (Path(__file__).resolve().parent.parent
                / "tower" / "static" / "chat-cache-panel.js").read_text(encoding="utf-8")
    assert "ae_helm_tab" in panel_js
    assert "ae_helm_fold" in panel_js


# ── /api/model: provider + ladder, read-only ─────────────────────────────

class _PlainProvider:
    name = "anthropic"


class _RungStub:
    def __init__(self, label):
        self.label = label


class _LadderStub:
    name = "fallback"

    def __init__(self):
        self._rungs = [_RungStub("anthropic:claude-fable-5"),
                       _RungStub("gemini:gemini-3.1-pro")]
        self._active = 1

    @property
    def active_label(self):
        return self._rungs[self._active].label


class _Agent:
    def __init__(self, provider):
        self.model = "claude-fable-5"
        self.provider = provider


def _client(provider):
    app = create_tower(agent=_Agent(provider), scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


def test_api_model_plain_provider():
    d = _client(_PlainProvider()).get("/api/model").get_json()
    assert d["provider"] == "anthropic"
    assert d["ladder"] is None
    assert d["current"] == "claude-fable-5"
    assert isinstance(d["models"], list) and d["models"]


def test_api_model_reports_the_ladder():
    d = _client(_LadderStub()).get("/api/model").get_json()
    assert d["provider"] == "fallback"
    assert d["ladder"]["rungs"] == ["anthropic:claude-fable-5",
                                    "gemini:gemini-3.1-pro"]
    assert d["ladder"]["active"] == "gemini:gemini-3.1-pro"
    assert d["ladder"]["demoted"] is True


def test_api_model_survives_agentless_construction():
    """A stub without .provider must not break the endpoint."""

    class Bare:
        model = "m"

    app = create_tower(agent=Bare(), scheduler=None)
    app.config["TESTING"] = True
    d = app.test_client().get("/api/model").get_json()
    assert d["provider"] is None
    assert d["ladder"] is None


# ── Template structural integrity (guards against truncation regressions) ────────

def test_template_is_well_formed_html():
    """The template must have closing body and html tags.
    Guards against a repeat of 0752522 which truncated the file mid-JS,
    removing </body></html> and 327 lines of HTML/overlays."""
    assert "</body>" in TEMPLATE, "chat.html is missing </body> — likely truncated"
    assert "</html>" in TEMPLATE, "chat.html is missing </html> — likely truncated"
    # Sanity: the file must be at least 1600 lines (pre-regression baseline)
    line_count = TEMPLATE.count("\n")
    assert line_count >= 1600, (
        f"chat.html is suspiciously short ({line_count} lines) — "
        f"possible truncation; baseline is ~1660+"
    )


def test_history_loads_on_page_open():
    """loadHistory(true) must be called on page load, not only via setInterval.
    Guards against the regression introduced in 0752522 where the initial call
    was lost, causing an empty chat window for the first 5 seconds after open."""
    assert "loadHistory(true)" in TEMPLATE, (
        "loadHistory(true) is missing — history will only load after the first "
        "5-second poll fires, making the chat appear empty on open"
    )


def test_cascade_counts_loaded_on_startup():
    """loadCascadeCounts must be called at startup so the cascade affordances
    (tool-use 'hands' on messages) appear without waiting for the setInterval."""
    assert "loadCascadeCounts()" in TEMPLATE


def test_key_modal_present_in_brain_pane():
    """The key-check modal must be in the template for the grouped model picker
    to function — locking a model shows this modal to collect the API key."""
    assert 'id="keyModal"' in TEMPLATE
    assert 'id="kmInput"' in TEMPLATE
    assert 'id="kmSave"' in TEMPLATE


def test_memory_and_soul_overlays_present():
    """The memory and soul overlays must survive template edits.
    These are the panels opened by the Memory and Soul buttons."""
    assert 'id="memOvl"' in TEMPLATE, "memory overlay is missing"
    assert 'id="soulOvl"' in TEMPLATE, "soul overlay is missing"


def test_dreams_panel_present():
    """The Dreams panel must survive template edits."""
    assert 'id="dreamOvl"' in TEMPLATE, "dreams panel is missing"


def test_chat_template_javascript_is_valid():
    """All <script> blocks in chat.html must parse without syntax errors.
    Uses Node.js (new Function(...)) — same check as the manual verification.
    Guards against the recurring pattern of JS syntax errors breaking the
    entire page (v0.21.24 corridor-switcher, v0.21.34 model picker).
    Skipped when node is not available (CI without node)."""
    import shutil, subprocess, textwrap
    if not shutil.which("node"):
        import pytest
        pytest.skip("node not available — JS syntax check skipped")
    import re
    script_blocks = re.findall(r"<script[^>]*>([\s\S]*?)</script>", TEMPLATE)
    errors = []
    for i, block in enumerate(script_blocks):
        # The block goes in on stdin, not argv: chat.html's main block outgrew
        # Linux's 128 KiB single-argument limit (MAX_ARG_STRLEN) on 2026-10-08,
        # and the check died with E2BIG instead of checking anything.
        result = subprocess.run(
            ["node", "-e", "let s='';process.stdin.setEncoding('utf8');"
             "process.stdin.on('data',d=>s+=d).on('end',()=>{new Function(s)})"],
            input=block, capture_output=True, text=True
        )
        if result.returncode != 0:
            first_line = result.stderr.splitlines()[0] if result.stderr else "?"
            errors.append(f"block {i}: {first_line}")
    assert not errors, (
        f"JavaScript syntax errors in chat.html ({len(errors)} block(s)):\n"
        + "\n".join(errors)
    )


def test_script_never_binds_elements_parsed_after_it():
    """Execute chat.html's script in PARSE ORDER with a stub DOM: ids that
    appear in the HTML *before* the <script> resolve to stubs; ids that only
    appear *after* it resolve to null — exactly as the browser sees them at
    script-execution time. Any unguarded property access on a late element
    (e.g. kmSave.addEventListener) throws here as it does in the field,
    where it killed every listener wired after it (v0.22.1 menu-buttons wound:
    Memory/Soul/Skills/Dreams dead, keyModal was defined after </script>).
    Skipped when node is not available."""
    import re, shutil, subprocess, tempfile, os
    if not shutil.which("node"):
        import pytest
        pytest.skip("node not available — runtime parse-order check skipped")
    m = re.search(r"<script[^>]*>([\s\S]*?)</script>", TEMPLATE)
    assert m, "no script block found in chat.html"
    script = m.group(1)
    pre_html = TEMPLATE[:m.start()]
    pre_ids = set(re.findall(r'id="([^"]+)"', pre_html))
    harness = """
'use non-strict';
const PRE_IDS = new Set(%s);
function makeStub(){
  const h = {
    get(t, p){
      if (p === Symbol.toPrimitive) return () => 'null';
      if (p === Symbol.iterator) return function*(){};
      if (p === 'length') return 0;
      return makeStub();
    },
    apply(){ return makeStub(); },
    construct(){ return makeStub(); },
    set(){ return true; },
    has(){ return true; },
  };
  return new Proxy(function(){}, h);
}
const documentStub = new Proxy({
  getElementById(id){ return PRE_IDS.has(id) ? makeStub() : null; },
}, {
  get(t, p){ return p in t ? t[p] : makeStub(); },
  set(){ return true; },
});
const vm = require('vm');
const store = { document: documentStub, console: console };
const sandbox = new Proxy(store, {
  get(t, p){
    if (p in t) return t[p];
    if (p === Symbol.unscopables) return undefined;
    return makeStub();
  },
  set(t, p, v){ t[p] = v; return true; },
  has(){ return true; },
});
const fs = require('fs');
const src = fs.readFileSync(process.argv[2], 'utf8');
try {
  vm.runInContext(src, vm.createContext(sandbox), { filename: 'chat-inline.js' });
  console.log('PARSE_ORDER_OK');
} catch (e) {
  console.error('PARSE_ORDER_FAIL: ' + e.message);
  process.exit(1);
}
""" % json.dumps(sorted(pre_ids))
    with tempfile.TemporaryDirectory() as td:
        js_path = os.path.join(td, "chat_inline.js")
        harness_path = os.path.join(td, "harness.js")
        with open(js_path, "w") as f:
            f.write(script)
        with open(harness_path, "w") as f:
            f.write(harness)
        result = subprocess.run(
            ["node", harness_path, js_path],
            capture_output=True, text=True, timeout=30
        )
    assert result.returncode == 0, (
        "chat.html script binds an element that is only parsed AFTER the "
        "script block — in the browser this throws at load time and kills "
        "every listener wired after it.\n" + result.stderr.strip()
    )


def test_chart_close_handlers_do_not_depend_on_retired_pill():
    import json
    import shutil
    import subprocess
    import pytest
    node = shutil.which('node')
    if not node:
        pytest.skip('node unavailable')
    start = TEMPLATE.index('  function _initChartOvl(){')
    end = TEMPLATE.index('  loadCompass(); loadChart();', start)
    js = '''
const handlers = {};
const overlay = {classList:{remove:n=>handlers.removed=n},
                 addEventListener:(n,f)=>handlers.outside=f};
const close = {addEventListener:(n,f)=>handlers.close=f};
const document = {getElementById:id=>({chartOvl:overlay,chartClose:close}[id]||null)};
''' + TEMPLATE[start:end] + '''
_initChartOvl();
handlers.close();
if(handlers.removed!=='open')throw Error('Close failed');
handlers.removed=null;
handlers.outside({target:overlay});
if(handlers.removed!=='open')throw Error('Backdrop close failed');
console.log('ok');
'''
    result = subprocess.run([node, '-e', js], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
