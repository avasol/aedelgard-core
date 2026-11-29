"""The navigator steers only from conversation, and never over a deliberate heading.

2026-10-05: a silent reflection tick's dream thread (Gamedev) shifted a live,
mind-set heading `finances` -> `gamedev` at 3.1 vs 0.0. Galadriel's review asked
for an allowlist (not a denylist), set_by == "user" kept absolute, and the
zero-score case below.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import compass_navigator as nav  # noqa: E402
from harness import compass as compass_mod  # noqa: E402


@pytest.fixture
def reg(monkeypatch):
    state = {"corridors": ["finances", "gamedev"], "current": None, "set": []}
    monkeypatch.setattr(compass_mod, "_load", lambda: [{"name": n} for n in state["corridors"]])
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


def _talk(*texts):
    return [{"role": "user" if i % 2 == 0 else "assistant", "content": t} for i, t in enumerate(texts)]


def _cfg(tmp_path):
    (tmp_path / "visions").mkdir(exist_ok=True)
    (tmp_path / "visions" / "gamedev.json").write_text(json.dumps({"keywords": [r"\bnavmesh\b", r"\bgodot\b"]}))
    return tmp_path


LOUD = _talk(*["gamedev navmesh godot"] * 8)  # 3 patterns x 5.2 weight = 15.6


CARTO = _talk("gamedev", "gamedev again", "gamedev gamedev", "more gamedev")


def test_allowlist_is_by_default():
    assert nav.is_conversation_channel("tower")
    assert nav.is_conversation_channel("123456789012345678")
    for ch in ("reflection", "morning", "goodnight", "heartbeat", "wake",
               "job_watcher", "knock-peer", "dead_drop", "some_new_system_channel", "", None):
        assert not nav.is_conversation_channel(ch), ch


def test_reflection_turn_never_steers(reg):
    reg["current"] = {"name": "finances", "bearing": "", "set_by": "mind"}
    assert nav.auto_shift_compass(CARTO, channel_id="reflection") is None
    assert reg["set"] == []


def test_system_turn_on_tower_never_steers(reg):
    reg["current"] = {"name": "finances", "bearing": "", "set_by": "mind"}
    msgs = CARTO + [{"role": "user", "content": "[SYSTEM:DEAD_DROP] 1 sealed letter"}]
    assert nav.auto_shift_compass(msgs, channel_id="tower") is None


def test_reflection_mentioning_rival_three_times_leaves_mind_heading(reg):
    reg["current"] = {"name": "finances", "bearing": "personal finance work", "set_by": "mind"}
    msgs = _talk("gamedev", "gamedev", "gamedev")
    assert nav.auto_shift_compass(msgs, channel_id="reflection") is None
    assert nav.auto_shift_compass(msgs, channel_id="tower") is None
    assert reg["set"] == []


def test_deliberate_heading_with_zero_score_beats_rival_scoring_ten(reg, tmp_path):
    reg["current"] = {"name": "finances", "bearing": "personal finance work", "set_by": "mind"}
    cfg = _cfg(tmp_path)
    s = nav.score_conversation(LOUD, ["finances", "gamedev"], config_dir=cfg)
    assert s["finances"] == 0.0 and s["gamedev"] >= 10
    assert nav.auto_shift_compass(LOUD, config_dir=cfg, channel_id="tower") is None
    assert reg["set"] == []


def test_user_set_heading_stays_absolute(reg, tmp_path):
    reg["current"] = {"name": "finances", "bearing": "auto-navigated", "set_by": "user"}
    assert nav.auto_shift_compass(LOUD, config_dir=_cfg(tmp_path), channel_id="tower") is None


def test_auto_navigated_heading_can_still_shift_on_clear_conversation(reg, tmp_path):
    reg["current"] = {"name": "finances", "bearing": "auto-navigated", "set_by": "mind"}
    assert nav.auto_shift_compass(LOUD, config_dir=_cfg(tmp_path), channel_id="tower") == "gamedev"
    assert reg["set"][-1] == ("gamedev", "auto-navigated", "mind")


def test_zero_current_score_doubles_the_bar(reg):
    reg["current"] = {"name": "finances", "bearing": "auto-navigated", "set_by": "mind"}
    # 3.4 >= MIN_WINNER_SCORE but < 2x: zero is no evidence, so no shift
    assert nav.auto_shift_compass(_talk("gamedev", "gamedev", "gamedev", "gamedev"),
                                  channel_id="tower") is None


def test_agent_passes_channel_id():
    src = (ROOT / "harness" / "agent.py").read_text(encoding="utf-8")
    assert "channel_id=channel_id" in src.split("auto_shift_compass", 1)[1][:800]
