"""The Steward cannot set down a dream, and the Dreamer is told the truth.

Two gaps left by the Steward/Dreamer split (1.28.136-mind):

1. "The Steward never touches the ambient dream threads" was only a request in
   its prompt. `thread_close` answered any turn, a Steward turn included.
2. The Dreamer's prompt said a drawer filed with origin='reflection' advances
   the thread. Nothing does that: the harness records the start of the tick's
   reply (harness/steward_dreamer.py, reflection_routine).

The ambient state file is found through AEDELGARD_CONFIG_DIR; the tests point
it at tmp_path so they never touch a live mind.
"""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness import steward_dreamer, tools  # noqa: E402
from harness.ambient import AmbientState  # noqa: E402


@pytest.fixture(autouse=True)
def _steward_dreamer_switched_on(monkeypatch):
    """These tests exercise Steward & Dreamer, which are off unless switched on."""
    monkeypatch.setenv("AEDELGARD_STEWARD_DREAMER", "1")


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_CONFIG_DIR", str(tmp_path))
    return tmp_path


def _state(cfg):
    return json.loads((cfg / "ambient_state.json").read_text(encoding="utf-8"))


def _close(conversation):
    return asyncio.run(tools.execute_tool(
        "thread_close", {"resolution": "set down"}, conversation=conversation))


def test_a_steward_turn_cannot_close_the_dream_thread(cfg):
    AmbientState(str(cfg)).seed_thread("what does the gate read?", "structure")

    out = _close("steward")

    st = _state(cfg)
    assert st["current_thread"] is not None, "the Steward closed the Dreamer's thread"
    assert st["current_thread"]["status"] == "open"
    assert st["history"] == []
    assert "dreamer" in out.lower()


@pytest.mark.parametrize("conversation", ["reflection", "tower", None])
def test_every_other_turn_still_closes_it(cfg, conversation):
    AmbientState(str(cfg)).seed_thread("what does the gate read?", "structure")

    _close(conversation)

    st = _state(cfg)
    assert st["current_thread"] is None
    assert len(st["history"]) == 1


def test_the_dreamer_prompt_does_not_promise_a_drawer_advances_the_thread():
    text = steward_dreamer.reflection_prompt("")
    assert "origin='reflection'" not in text
    assert "advances the thread with it" not in text


def test_the_dreamer_prompt_says_what_the_harness_really_records():
    text = " ".join(steward_dreamer.reflection_prompt("").split())
    assert "your reply" in text
    assert "400 characters" in text
    assert "thread_close" in text
