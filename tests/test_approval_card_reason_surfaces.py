"""The card's static sentence is gone, and the reason reaches every surface (I-026).

Companion to test_approval_card_specificity.py: that file proves the classifier
and the reason-builder; this one proves the two card SURFACES no longer print
the blanket "delete files, change infrastructure, or spend money" sentence, and
that the Tower card renders the reason the event carries.
"""

from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent


def _read(rel: str) -> str:
    return (_REPO / rel).read_text(encoding="utf-8")


def test_static_sentence_is_gone_everywhere():
    """The wound: one sentence naming all three dangers, printed every time."""
    for rel in ("tower/templates/chat.html", "harness/local_approval.py"):
        src = _read(rel)
        assert "delete files, change infrastructure, or spend money" not in src, rel


def test_tower_card_renders_the_event_reason():
    html = _read("tower/templates/chat.html")
    assert "ev.reason" in html, (
        "the Tower approval card must render the reason the event carries"
    )


def test_console_card_uses_the_single_source():
    src = _read("harness/local_approval.py")
    assert "card_reason" in src, (
        "the console card must build its sentence from safety.card_reason"
    )


def test_event_carries_the_reason():
    src = _read("harness/ui_approval.py")
    assert "card_reason" in src and "reason=_reason" in src, (
        "the approval_request event must carry the reason to the surfaces"
    )
