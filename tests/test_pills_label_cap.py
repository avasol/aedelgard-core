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
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOWER = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
EDGE = (ROOT / "tower" / "edge_widget" / "index.html").read_text(encoding="utf-8")


def test_python_cap_is_120():
    from harness import pills
    assert pills._MAX_LABEL_LEN == 120


def test_python_accepts_120_refuses_121_and_keeps_other_rules():
    from harness import pills
    assert pills.split("x\n[[options: " + "a" * 120 + "]]") == ("x", ["a" * 120])
    assert pills.split("x\n[[options: " + "a" * 121 + "]]")[1] == []
    assert pills.split("x\n[[options: A | B | C | D | E]]")[1] == []      # still max four
    assert pills.split("x\n[[options: A | ]]")[1] == []                    # still no empty label


def test_tower_mirror_uses_the_same_cap():
    m = re.search(r"/\* pills:begin \*/(.*?)/\* pills:end \*/", TOWER, re.S)
    assert m, "pills:begin/end markers not found in chat.html"
    body = m.group(1)
    assert "120" in body and "80" not in body


def test_edge_mirror_uses_the_same_cap():
    m = re.search(r"/\* pills:begin \*/(.*?)/\* pills:end \*/", EDGE, re.S)
    assert m, "pills:begin/end markers not found in edge_widget/index.html"
    body = m.group(1)
    assert "120" in body and "80" not in body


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
    # a label of 81 characters -> 0 buttons. The article must name the
    # FAILURE, not only the limit: the 2026-10-27 lesson (a rule the author
    # cannot see fails silently) applied to the consequence instead of to
    # the number. Both halves are pinned against the code, not a literal.
    from harness import constitution, pills
    assert "dropped whole" in constitution.PILLS
    assert "dead text" in constitution.PILLS
    # And the claim must be TRUE of the shipped grammar, not just written:
    assert pills.split("x\n[[options: a | b | c | d | e]]")[1] == []
    assert pills.split("x\n[[options: " + "a" * 121 + "]]")[1] == []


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
