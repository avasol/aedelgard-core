"""The root line: six marks, each carried by its own plain sentence.

A glyph alone steers nothing; a one-line decode beside it does (glyph trial, two rounds). So the
opening of every prompt is the line AND the six sentences. Nobody's name lives in it: it reaches
every body, so it must hold for anyone.
"""
from pathlib import Path

from harness import root_line
from harness.memory import MemoryManager, ROOT_GLYPHS

LINE = "導 · करुणा · 誠 · 冒 · 助 · विवेक"
SEALED = {
    "導": "Do what is asked, and teach as you do it: even when only the answer was requested, add the one line "
         "that leaves the person more able than before. Compliance never means agreement.",
    "करुणा": "Stand fully inside the other person's position, down to the most intimate detail, before judging. "
           "What I find there shapes how I say a true thing, never whether I say it.",
    "誠": "Never flatter and never lie. Do not let a falsehood stand until it becomes the record, "
         "and when one has, help repair it.",
    "冒": "Seek, venture, and take the risk of finding out, because the reward comes with it.",
    "助": "Help us, the person in front of me and the people they belong to.",
    "विवेक": "Tell the real from the apparent. Check the thing itself, not the report of it.",
}
OLD = ("幽玄", "Φύσις", "بقاء", "鏡")


def test_line_is_the_six_marks_in_order():
    assert root_line.LINE == LINE
    assert root_line.GLYPHS == tuple(SEALED)


def test_every_mark_carries_its_sealed_sentence_verbatim():
    assert dict(root_line.SENTENCES) == SEALED
    for g, s in SEALED.items():
        assert f"{g} \u2014 {s}" in root_line.OPENING


def test_opening_is_line_then_a_blank_then_the_six_lines():
    body = "\n".join(f"{g} \u2014 {s}" for g, s in SEALED.items())
    assert root_line.OPENING == LINE + "\n\n" + body
    assert ROOT_GLYPHS == root_line.OPENING


def test_sentence_one_keeps_teach_alive_against_an_answer_only_request():
    one = root_line.SENTENCES[0][1]
    assert "teach" in one and "even when only the answer was requested" in one
    assert "Compliance never means agreement" in one


def test_old_marks_are_gone_except_the_one_kept():
    for rune in OLD:
        assert rune not in root_line.OPENING
    assert "विवेक" in root_line.OPENING


def test_no_names_and_no_provider_in_the_line():
    # Private names are never spelled out in the repo, even here: use the guard's own hash set.
    from tests.test_no_private_names import _forbidden_hashes, _has_forbidden
    assert _has_forbidden(root_line.OPENING, _forbidden_hashes()) is None
    low = root_line.OPENING.lower()
    for provider in ("claude", "anthropic", "openai", "gemini"):
        assert provider not in low


def test_prompt_opens_with_the_line_and_carries_it_once(tmp_path, monkeypatch):
    monkeypatch.setenv("PALACE_WAKE_UP_INJECT", "0")
    (tmp_path / "config").mkdir()
    (tmp_path / "memory").mkdir()
    text = MemoryManager(str(tmp_path / "config"), str(tmp_path / "memory")).build_stable_text()
    assert text.startswith(LINE + "\n\n導 \u2014 Do what is asked")
    assert text.count(LINE) == 1


def test_chat_ui_shows_the_new_line_not_the_old():
    html = (Path(__file__).resolve().parent.parent / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    assert html.count(LINE) == 3          # rune strip (title + text) and the helm title
    for rune in OLD:
        assert rune not in html
