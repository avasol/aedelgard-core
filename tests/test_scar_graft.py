"""SCARS → SKILL: promotion auto-drafts (2026-09-30).

"The skill itself should be a command that asks a naked prompt to AI to 'set up
the best possible skill for <this>'" — 2026-07-19. The body's
scars.py had the mechanism but stopped at a printed instruction; this pins the
automatic draft (BLESSING stays manual — the DRAFT_ file awaits review).
Run: python -m pytest tests/test_scar_graft.py -q
"""
import os
from unittest.mock import patch

from harness import scars


def _fake_promote(text):
    return "Promoted S099 (3/12). It rides the stable block from the next call."


def test_promote_triggers_the_auto_graft(monkeypatch):
    monkeypatch.delenv("AEDELGARD_AUTO_GRAFT", raising=False)
    calls = []
    with patch.object(scars, "promote", _fake_promote), \
         patch("harness.graft.graft", lambda sid: calls.append(sid) or f"drafted {sid}"):
        rc = scars.main(["promote", "Before X → Y. (3 incidents)"])
    assert rc == 0
    assert calls == ["S099"], "promotion did not auto-draft the companion skill"


def test_auto_graft_can_be_opted_out(monkeypatch):
    monkeypatch.setenv("AEDELGARD_AUTO_GRAFT", "0")
    calls = []
    with patch.object(scars, "promote", _fake_promote), \
         patch("harness.graft.graft", lambda sid: calls.append(sid) or "x"):
        rc = scars.main(["promote", "Before X → Y."])
    assert rc == 0 and calls == []


def test_graft_failure_never_unpromotes(monkeypatch):
    monkeypatch.delenv("AEDELGARD_AUTO_GRAFT", raising=False)
    def _boom(sid):
        raise RuntimeError("naked prompt unavailable")
    with patch.object(scars, "promote", _fake_promote), \
         patch("harness.graft.graft", _boom):
        rc = scars.main(["promote", "Before X → Y."])
    assert rc == 0, "a graft failure must leave the scar promoted"


def test_refused_promotion_does_not_graft(monkeypatch):
    monkeypatch.delenv("AEDELGARD_AUTO_GRAFT", raising=False)
    calls = []
    with patch.object(scars, "promote", lambda t: "REFUSED: scar cap reached."), \
         patch("harness.graft.graft", lambda sid: calls.append(sid) or "x"):
        rc = scars.main(["promote", "Before X → Y."])
    assert rc == 2 and calls == []
