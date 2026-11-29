"""An automatic heading shift is announced in the reply, not only in the header.

Galadriel 2026-10-05: "A shift the human only catches from the header is
half-announced." The note is presentation-only: present() shows it, while the
reply text that history and the journal see stays untouched.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import response_status as rs  # noqa: E402


def _turn(fn):
    state = {"heading": "finances", "model": "m", "model_source": "configured"}
    tok = rs._turn.set(state)
    try:
        fn()
    finally:
        rs._turn.reset(tok)
    return state


def test_shift_is_recorded_on_the_turn_and_presented():
    state = _turn(lambda: rs.note_heading_shift("finances", "gamedev"))
    reply = rs.Reply("Hello.", state)
    shown = rs.present(reply)
    assert str(reply) == "Hello."                      # history/journal text untouched
    assert shown.rstrip().endswith("Say so if that is wrong._")
    assert "finances → gamedev" in shown
    assert shown.index("Hello.") < shown.index("Heading shifted")


def test_no_shift_no_note():
    state = _turn(lambda: None)
    assert "Heading shifted" not in rs.present(rs.Reply("Hello.", state))


def test_shift_from_empty_heading_and_markup_is_neutralised():
    state = _turn(lambda: rs.note_heading_shift("", "*evil* <b>x</b>"))
    shown = rs.present(rs.Reply("ok", state))
    assert "no heading → evil bx" in shown


def test_note_outside_a_turn_is_a_noop():
    rs.note_heading_shift("a", "b")  # no ContextVar state: must not raise


def test_navigator_records_the_shift(monkeypatch, tmp_path):
    import json
    (tmp_path / "visions").mkdir()
    (tmp_path / "visions" / "taxes.json").write_text(json.dumps({"keywords": [r"\bvat\b", r"\binvoice\b"]}))
    from harness import compass_navigator as nav
    from harness import compass as compass_mod
    cur = {"name": "garden", "bearing": "auto-navigated", "set_by": "mind"}
    monkeypatch.setattr(compass_mod, "_load", lambda: [{"name": "garden"}, {"name": "taxes"}])
    monkeypatch.setattr(compass_mod, "current", lambda: cur)
    monkeypatch.setattr(compass_mod, "set_compass", lambda name, bearing="", set_by="mind": {"name": name})
    msgs = [{"role": "user" if i % 2 == 0 else "assistant", "content": "taxes vat invoice"} for i in range(8)]
    state = _turn(lambda: nav.auto_shift_compass(msgs, config_dir=tmp_path, channel_id="tower"))
    assert state.get("heading_shift") == {"from": "garden", "to": "taxes"}
