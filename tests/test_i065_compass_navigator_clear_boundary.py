"""Acceptance tests for I-065: compass_navigator must not reopen a cleared heading.

Verifies:
1. score_conversation truncates its lookback at the most recent compass_clear
   turn (excluding pre-clear turns and the compass_clear turn's own closing reply).
2. auto_shift_compass skips shifting when compass_clear ran in the current turn.
3. auto_shift_compass skips shifting when compass_set ran in the current turn.
4. Post-clear conversation on a new topic CAN still score and auto-shift once
   sufficient post-clear evidence accumulates (outside cooldown).
5. When current() is None and the most recent corridor in history(1) has a fresh
   closed_at timestamp (e.g. UI DELETE /api/compass), auto_shift_compass honours
   the CLEAR_COOLDOWN_SEC cooldown and defers; once expired, it may shift again.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import compass as compass_mod  # noqa: E402
from harness import compass_navigator as nav  # noqa: E402


@pytest.fixture
def reg(monkeypatch):
    state = {
        "corridors": [{"name": "finances"}, {"name": "gamedev"}],
        "current": None,
        "set": [],
    }
    monkeypatch.setattr(compass_mod, "_load", lambda: list(state["corridors"]))
    monkeypatch.setattr(compass_mod, "current", lambda: state["current"])

    def _set(name, bearing="", set_by="mind"):
        state["set"].append((name, bearing, set_by))
        state["current"] = {"name": name, "bearing": bearing, "set_by": set_by}
        return state["current"]

    monkeypatch.setattr(compass_mod, "set_compass", _set)
    try:
        import tower.app as tapp
        monkeypatch.setattr(tapp, "_compass_push", lambda ev: None, raising=False)
    except Exception:
        pass
    return state


def _cfg(tmp_path: Path) -> Path:
    (tmp_path / "visions").mkdir(exist_ok=True)
    (tmp_path / "visions" / "gamedev.json").write_text(
        json.dumps({"keywords": [r"\bnavmesh\b", r"\bgodot\b"]}),
        encoding="utf-8",
    )
    return tmp_path


def _loud_turns(n: int = 4) -> list[dict]:
    msgs: list[dict] = []
    for _ in range(n):
        msgs.append({"role": "user", "content": "gamedev navmesh godot"})
        msgs.append({"role": "assistant", "content": "working on gamedev navmesh godot"})
    return msgs


def _compass_clear_turn(reply: str = "Compass cleared — gamedev navmesh godot closed.") -> list[dict]:
    return [
        {"role": "user", "content": "Clear the compass for tonight"},
        {
            "role": "assistant",
            "content": [
                {"type": "text", "text": "Clearing the compass now."},
                {"type": "tool_use", "id": "tu_clr_1", "name": "compass_clear", "input": {"reason": "done"}},
            ],
        },
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "tu_clr_1", "content": "Compass cleared."},
            ],
        },
        {"role": "assistant", "content": reply},
    ]


def test_score_conversation_truncates_at_compass_clear_turn(tmp_path):
    cfg = _cfg(tmp_path)
    msgs = _loud_turns(4) + _compass_clear_turn()
    scores = nav.score_conversation(msgs, ["finances", "gamedev"], config_dir=cfg)
    assert scores["gamedev"] == 0.0
    assert scores["finances"] == 0.0


def test_auto_shift_skips_when_compass_clear_ran_in_current_turn(reg, tmp_path):
    cfg = _cfg(tmp_path)
    msgs = _loud_turns(4) + _compass_clear_turn()
    assert nav.auto_shift_compass(msgs, config_dir=cfg, channel_id="tower") is None
    assert reg["set"] == []


def test_pre_clear_turns_do_not_bleed_into_subsequent_quiet_turn(reg, tmp_path):
    cfg = _cfg(tmp_path)
    msgs = _loud_turns(4) + _compass_clear_turn() + [
        {"role": "user", "content": "Keep it ready for another day, goodnight."},
        {"role": "assistant", "content": "Goodnight, compass remains clear."},
    ]
    scores = nav.score_conversation(msgs, ["finances", "gamedev"], config_dir=cfg)
    assert scores["gamedev"] == 0.0
    assert nav.auto_shift_compass(msgs, config_dir=cfg, channel_id="tower") is None
    assert reg["set"] == []


def test_post_clear_turns_can_still_navigate_on_new_evidence(reg, tmp_path):
    cfg = _cfg(tmp_path)
    msgs = _loud_turns(3) + _compass_clear_turn() + _loud_turns(3)
    scores = nav.score_conversation(msgs, ["finances", "gamedev"], config_dir=cfg)
    assert scores["gamedev"] >= nav.MIN_WINNER_SCORE
    assert nav.auto_shift_compass(msgs, config_dir=cfg, channel_id="tower") == "gamedev"
    assert reg["set"][-1] == ("gamedev", nav.AUTO_BEARING, "mind")


def test_auto_shift_skips_when_compass_set_ran_in_current_turn(reg, tmp_path):
    cfg = _cfg(tmp_path)
    # Even if current() is an auto-navigated heading or empty, compass_set in this turn blocks auto-shift
    reg["current"] = {"name": "finances", "bearing": nav.AUTO_BEARING, "set_by": "mind"}
    msgs = _loud_turns(4) + [
        {"role": "user", "content": "Focus on finances now"},
        {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": "tu_set_1", "name": "compass_set", "input": {"name": "finances"}},
            ],
        },
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "tu_set_1", "content": "Compass set."},
            ],
        },
        {"role": "assistant", "content": "Heading set to finances."},
    ]
    assert nav.auto_shift_compass(msgs, config_dir=cfg, channel_id="tower") is None
    assert reg["set"] == []


def test_recent_ui_clear_cooldown_blocks_auto_reopen(reg, tmp_path):
    cfg = _cfg(tmp_path)
    recent_closed = (datetime.now(timezone.utc) - timedelta(seconds=15)).isoformat(timespec="seconds")
    reg["corridors"] = [
        {"name": "finances"},
        {"name": "gamedev", "closed_at": recent_closed, "closed_by": "user"},
    ]
    reg["current"] = None
    assert nav.auto_shift_compass(_loud_turns(4), config_dir=cfg, channel_id="tower") is None
    assert reg["set"] == []


def test_expired_clear_cooldown_allows_navigation(reg, tmp_path):
    cfg = _cfg(tmp_path)
    old_closed = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds")
    reg["corridors"] = [
        {"name": "finances"},
        {"name": "gamedev", "closed_at": old_closed, "closed_by": "user"},
    ]
    reg["current"] = None
    assert nav.auto_shift_compass(_loud_turns(4), config_dir=cfg, channel_id="tower") == "gamedev"
    assert reg["set"][-1] == ("gamedev", nav.AUTO_BEARING, "mind")
