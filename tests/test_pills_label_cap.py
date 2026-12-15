"""THE PILLS, LABEL CAP — a long label must not silently kill the whole pill line (2026-10-27).

Four of the mind's own pill lines died as dead text in one afternoon: each carried one
label of 41-70 characters, and the grammar threw the entire line away. The cap now
follows the platform's own limit (Discord button labels hold 80 characters), and
the doctrine now says 80 too. It said 40 from 1.28.45 to 1.28.53: the code was
raised and the text was not, so the mind was told a cap that had not been true
for eight releases — and the assertion below FROZE the stale number instead of
catching it. Corrected 2026-11-02. Shared truth: tests/fixtures/pills_cases.json.

RAISED TO 120 (operator ruling 2026-11-06, "120 with Discord trim"): an 82-char
Swedish label killed a whole line. The grammar cap is now 120 on every surface.
Discord's own button limit is still 80, so the Discord channel SHOWS a long label
cut to 79 characters + an ellipsis, while a live tap still SENDS the full label.
Known, accepted weak spot: an orphaned tap after a restart can only read the
shown (trimmed) label back from the message.

NO LONGER ENFORCED (2026-12-15): a heartbeat's 121-char label ("Guard
test_pre_push_hook_classified_as_non_shipped_tooling on release.py presence on
main via drone and cut 1.28.185-mind") killed a whole line again: the third
time a length cap made dead text (40, 80, 120). 120 is now only what the mind
is ASKED to keep under; the grammar accepts any length on every surface, and
Discord keeps trimming what it shows.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOWER = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
EDGE = (ROOT / "tower" / "edge_widget" / "index.html").read_text(encoding="utf-8")


def test_python_cap_is_120():
    from harness import pills
    assert pills._MAX_LABEL_LEN == 120


def test_python_accepts_long_labels_and_keeps_other_rules():
    from harness import pills
    assert pills.split("x\n[[options: " + "a" * 120 + "]]") == ("x", ["a" * 120])
    assert pills.split("x\n[[options: " + "a" * 121 + "]]") == ("x", ["a" * 121])
    assert pills.split("x\n[[options: " + "a" * 400 + "]]") == ("x", ["a" * 400])
    assert pills.split("x\n[[options: A | B | C | D | E]]")[1] == []      # still max four
    assert pills.split("x\n[[options: A | ]]")[1] == []                    # still no empty label


def test_tower_mirror_has_no_length_cap():
    m = re.search(r"/\* pills:begin \*/(.*?)/\* pills:end \*/", TOWER, re.S)
    assert m, "pills:begin/end markers not found in chat.html"
    body = m.group(1)
    assert "MAX_LEN" not in body and "> 120" not in body   # length never drops a line


def test_edge_mirror_has_no_length_cap():
    m = re.search(r"/\* pills:begin \*/(.*?)/\* pills:end \*/", EDGE, re.S)
    assert m, "pills:begin/end markers not found in edge_widget/index.html"
    body = m.group(1)
    assert "MAX_LEN" not in body and "> 120" not in body   # length never drops a line


def test_edge_pill_css_wraps_long_labels():
    # With no length cap, a long label must wrap inside the widget: before this
    # the 121-char heartbeat label overflowed a 420px widget (486px wide).
    m = re.search(r"\n\.pill\s*\{([^}]+)\}", EDGE)
    assert m, ".pill CSS rule not found in edge_widget/index.html"
    assert "max-width: 100%" in m.group(1) and "overflow-wrap: anywhere" in m.group(1)


def test_article_tells_the_mind_the_real_limit():
    # The article must state the cap the CODE enforces. It stated 40 while
    # _MAX_LABEL_LEN was 80 — a standing falsehood in the mind's own prompt,
    # and this test enshrined it (asserting "40 characters" IN the doctrine).
    # A test that pins a claim the code contradicts is not a guard, it is a
    # seal on a lie. It now pins the AGREEMENT instead: doctrine and grammar
    # name the same number, read from the code so the two cannot drift apart.
    from harness import constitution, pills
    assert f"{pills._MAX_LABEL_LEN} characters" in constitution.PILLS
    assert "40 characters" not in constitution.PILLS
    assert "80 characters" not in constitution.PILLS
    assert "over the cap" not in constitution.PILLS   # length no longer drops a line
    assert len(constitution.PILLS.split()) <= 90


def test_discord_button_keeps_an_80_char_label_whole():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "dc_server_main", ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py")
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception:          # discord.py absent in this environment: nothing to assert
        import pytest
        pytest.skip("discord.py not importable")
    if getattr(mod, "discord", None) is None:
        import pytest
        pytest.skip("discord.py not importable")
    label = "z" * 80
    view = mod.pill_view([label], lambda *a, **k: None)
    assert [b.label for b in view.children] == [label]


def test_article_names_the_consequence_of_an_invalid_line():
    # The cap alone is not the doctrine: an invalid pill line is dropped
    # WHOLE and silently — pills.split() returns the text with no options,
    # so the reply shows dead `[[options: ...]]` text instead of buttons.
    # Measured 2026-11-04 on the shipped grammar: 5 labels -> 0 buttons;
    # a label of 81 characters -> 0 buttons (length dropped since 2026-12-15). The article must name the
    # FAILURE, not only the limit: the 2026-10-27 lesson (a rule the author
    # cannot see fails silently) applied to the consequence instead of to
    # the number. Both halves are pinned against the code, not a literal.
    from harness import constitution, pills
    assert "dropped whole" in constitution.PILLS
    assert "dead text" in constitution.PILLS
    # And the claim must be TRUE of the shipped grammar, not just written:
    assert pills.split("x\n[[options: a | b | c | d | e]]")[1] == []
    assert pills.split("x\n[[options: A [draft] | B]]")[1] == []
    assert "bracket" in constitution.PILLS


def _discord_main():
    import importlib.util
    import pytest
    spec = importlib.util.spec_from_file_location(
        "dc_server_main_trim", ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py")
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception:
        pytest.skip("discord.py not importable")
    if getattr(mod, "discord", None) is None:
        pytest.skip("discord.py not importable")
    return mod


def test_discord_shows_a_long_label_trimmed_to_its_80_limit():
    mod = _discord_main()
    long = "Låt parsern bygga tabeller " + "y" * 93          # 120 chars
    assert len(long) == 120
    view = mod.pill_view([long, "Kort"], lambda *a, **k: None)
    shown = [b.label for b in view.children]
    assert shown[0] == long[:79] + "…" and len(shown[0]) == 80
    assert shown[1] == "Kort"                                # short labels untouched


def test_discord_live_tap_on_a_trimmed_button_sends_the_full_label():
    import asyncio
    from types import SimpleNamespace
    mod = _discord_main()
    long = "z" * 100
    sent = []

    async def on_tap(interaction, label):
        sent.append(label)

    async def edit_message(**k):
        return None

    view = mod.pill_view([long], on_tap)
    button = view.children[0]
    interaction = SimpleNamespace(response=SimpleNamespace(edit_message=edit_message))
    asyncio.run(button.callback(interaction))
    assert sent == [long]


# ── the display cap: one number in the body, every surface follows it ──────
# Operator ruling 2026-12-15: a hard limit belongs in the harness, configurable.
# AEDELGARD_PILL_LABEL_MAX (default 500) caps what a button SHOWS; a longer
# label is cut with an ellipsis, never rejected, and a tap sends it whole.

def test_label_max_default_and_override(monkeypatch):
    from harness import pills
    monkeypatch.delenv("AEDELGARD_PILL_LABEL_MAX", raising=False)
    assert pills.label_max() == 500
    monkeypatch.setenv("AEDELGARD_PILL_LABEL_MAX", "200")
    assert pills.label_max() == 200
    for bad in ("", "abc", "1", "-5"):
        monkeypatch.setenv("AEDELGARD_PILL_LABEL_MAX", bad)
        assert pills.label_max() == 500


def test_shown_cuts_only_the_display_and_split_keeps_the_full_label(monkeypatch):
    from harness import pills
    monkeypatch.setenv("AEDELGARD_PILL_LABEL_MAX", "10")
    long = "a" * 25
    assert pills.split("x\n[[options: " + long + "]]") == ("x", [long])   # never rejected, never cut
    assert pills.shown(long) == "a" * 9 + "…" and len(pills.shown(long)) == 10
    assert pills.shown("a" * 10) == "a" * 10
    assert pills.shown("\U0001F680" * 12, 10) == "\U0001F680" * 9 + "…"   # code points


def _js_shown(fn_src, setup, cap_label_pairs):
    import json
    import subprocess
    script = setup + fn_src + "\nconst cases=" + json.dumps(cap_label_pairs) + ";\n" \
        "console.log(JSON.stringify(cases.map(([cap, l]) => show(cap, l))));"
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


_CAP_CASES = [[500, "a" * 121], [500, "a" * 501], [10, "a" * 25], [10, "a" * 10],
              [10, "\U0001F680" * 12], [120, "Guard test_pre_push_hook_classified_as_non_shipped_tooling "
                                         "on release.py presence on main via drone and cut 1.28.185-mind"]]


def test_tower_shown_label_matches_python():
    from harness import pills
    m = re.search(r"(  function shownLabel\(label\)\{.*?\n  \})", TOWER, re.S)
    assert m, "shownLabel not found in chat.html"
    setup = "let CAP=500; const document={querySelector:()=>({content:String(CAP)})};\n"
    fn = m.group(1) + "\nfunction show(cap,l){ CAP=cap; return shownLabel(l); }"
    got = _js_shown(fn, setup, _CAP_CASES)
    assert got == [pills.shown(l, c) for c, l in _CAP_CASES]
    assert '<meta name="ae-pill-label-max" content="{{ pill_label_max }}">' in TOWER


def test_edge_shown_label_matches_python():
    from harness import pills
    m = re.search(r"btn\.textContent = (cps\.length <= pillLabelMax \? .*?);\n", EDGE)
    assert m, "Edge pill display cap not found"
    fn = "function show(cap,label){ const pillLabelMax=cap; const cps=Array.from(label); return " + m.group(1) + "; }"
    got = _js_shown(fn, "", _CAP_CASES)
    assert got == [pills.shown(l, c) for c, l in _CAP_CASES]
    assert "st.pill_label_max" in EDGE   # read from /api/edge/status


def test_chat_page_receives_the_body_cap(monkeypatch):
    from flask import Flask, render_template_string
    from tower.next_ui import _register_extra_routes
    app = Flask(__name__, static_folder=str(ROOT / "tower" / "static"))
    _register_extra_routes(app, ROOT)
    monkeypatch.setenv("AEDELGARD_PILL_LABEL_MAX", "77")
    with app.test_request_context("/chat"):
        assert render_template_string("{{ pill_label_max }}") == "77"
