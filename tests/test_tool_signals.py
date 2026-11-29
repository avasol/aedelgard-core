"""WHAT A TOOL CALL IS, BEFORE IT RUNS — a wait is read from the command line and
a palace act from its input, by harness code; the event and the pulse carry it."""
from __future__ import annotations

from pathlib import Path

import pytest

from _prompt_body import make_tower
from harness import tool_signals as ts

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _forget():
    ts.clear()
    yield
    ts.clear()


@pytest.mark.parametrize("command, kind, seconds", [
    ("sleep 500", "exact", 500), ("sleep 1m", "exact", 60), ("sudo sleep 1.5", "exact", 1.5),
    ("sleep 1m 30s", "exact", 90), ("sleep 5; sleep 10", "exact", 15),
    ("Start-Sleep -Seconds 500", "exact", 500), ("start-sleep -s 5", "exact", 5), ("Start-Sleep 7", "exact", 7),
    ("Start-Sleep -Milliseconds 1500", "exact", 1.5), ("timeout /t 30 /nobreak", "exact", 30),
    ('powershell -Command "Start-Sleep -Seconds 20"', "exact", 20),
    ("sleep 30 && curl -s https://example.com", "at_least", 30),
    ('python -c "import time; time.sleep(120); print(1)"', "at_least", 120),
    ("until curl -sf http://x/health; do sleep 5; done", "open", None),
    ("wait 1234", "open", None), ("Wait-Process -Id 5", "open", None), ("sleep $DELAY", "open", None),
])
def test_a_wait_is_read_from_the_command_line(command, kind, seconds):
    assert ts.wait_of(command) == {"kind": kind, "seconds": seconds}


@pytest.mark.parametrize("command", ["ls -la", "echo 'sleep 500'", "timeout 30 make test", "git commit -m 'wait for it'", "", None])
def test_what_is_not_a_wait_is_not_called_one(command):
    assert ts.wait_of(command) is None


def test_the_start_event_carries_the_wait_and_the_shells_own_budget():
    assert ts.started("t1", "run_shell", {"command": "sleep 500"}) == {"wait": {"kind": "exact", "seconds": 500, "budget": 600}}
    assert ts.started("t2", "run_shell", {"command": "sleep 900", "timeout": 1200})["wait"]["budget"] == 1200
    assert ts.started("t3", "run_shell", {"command": "ls"}) == {} and ts.current() is None
    assert ts.started("t4", "read_file", {"path": "x"}) == {}


def test_explicit_shell_timeout_without_sleep_emits_budget_signal():
    got = ts.started("t5", "run_shell", {"command": "python worker.py --go", "timeout": 2400})
    assert got == {"wait": {"kind": "budget", "seconds": None, "budget": 2400}}
    now = ts.current()
    assert now is not None and now["id"] == "t5" and now["wait"] == {"kind": "budget", "seconds": None, "budget": 2400}
    assert "command" not in now
    # Clamped through _shell_timeout [5, 3600] and accepts numeric strings
    assert ts.started("t6", "run_shell", {"command": "python worker.py", "timeout": 9999}) == {
        "wait": {"kind": "budget", "seconds": None, "budget": 3600}
    }
    assert ts.started("t7", "run_shell", {"command": "python worker.py", "timeout": "180"}) == {
        "wait": {"kind": "budget", "seconds": None, "budget": 180}
    }
    # Missing, None, empty, non-numeric, or boolean timeout stays quiet
    for bad in (None, "", "not-a-number", True, False):
        assert ts.started("tb", "run_shell", {"command": "python worker.py", "timeout": bad}) == {}
    # Explicit sleep still wins over budget kind (carries both sleep seconds and timeout budget)
    assert ts.started("t8", "run_shell", {"command": "sleep 60", "timeout": 2400}) == {
        "wait": {"kind": "exact", "seconds": 60, "budget": 2400}
    }


def test_a_palace_act_names_its_place_and_never_its_words():
    got = ts.started("p1", "palace_search", {"query": "what did we decide", "wing": "agent", "room": "decisions"})
    assert got == {"palace": {"act": "search", "wing": "agent", "room": "decisions"}}
    assert ts.started("p2", "palace_add_drawer", {"content": "secret words", "topic": "t"}) == {"palace": {"act": "add", "wing": "agent"}}
    assert ts.started("p3", "palace_kg_add", {"subject": "a", "predicate": "b", "object": "c"}) == {"palace": {"act": "link"}}
    result = ("### 1. agent / decisions / hall=main\ntext\n\n### 2. agent / people / hall=main\ntext\n\n"
              "### 3. agent / decisions / hall=main\ntext")
    assert ts.finished("p1", "palace_search", result) == {"palace": {
        "act": "search", "ok": True, "hits": 3,
        "rooms": [{"wing": "agent", "room": "decisions", "n": 2}, {"wing": "agent", "room": "people", "n": 1}]}}
    assert ts.finished("p1", "palace_search", "[palace error] boom")["palace"] == {"act": "search", "ok": False, "hits": 0, "rooms": []}
    assert ts.finished("p1", "palace_search", "No drawers matched.")["palace"]["hits"] == 0
    assert ts.finished("x", "run_shell", "ok") == {}


def test_the_call_in_hand_is_remembered_until_it_ends():
    ts.started("t1", "run_shell", {"command": "sleep 500"})
    now = ts.current()
    assert now["id"] == "t1" and now["wait"]["seconds"] == 500 and 0 <= now["at"] - now["started"] < 5
    ts.finished("other", "run_shell", "")            # another call ending does not end this one
    assert ts.current() is not None
    ts.finished("t1", "run_shell", "")
    assert ts.current() is None
    ts.started("t2", "run_shell", {"command": "sleep 5"})
    ts.clear()                                        # a refused call is forgotten too
    assert ts.current() is None


def test_the_pulse_tells_a_page_that_was_not_listening():
    assert make_tower()[2].get("/api/pulse").get_json()["now"] is None
    ts.started("t1", "run_shell", {"command": "sleep 500"})
    now = make_tower()[2].get("/api/pulse").get_json()["now"]      # a pulse's first snapshot reads every source
    assert now["wait"] == {"kind": "exact", "seconds": 500, "budget": 600} and "command" not in now


def test_the_agent_and_the_page_carry_the_signal():
    agent = (ROOT / "harness/agent.py").read_text(encoding="utf-8")
    assert "**tool_signals.started(tool_id, tool_name, tool_input)" in agent
    assert "tool_signals.finished(tool_id, tool_name, result)" in agent
    ledger = agent[agent.index("    def _ledger("):]
    assert "tool_signals.clear(" in ledger[:ledger.index("\n    def ", 10)]      # every way a call ends passes the ledger
    chat = (ROOT / "tower/templates/chat.html").read_text(encoding="utf-8")
    for kind in ("tool_start", "tool_done"):
        line = next(l for l in chat.splitlines() if "ev.type==='" + kind + "'" in l)
        assert "new CustomEvent('ae:tool',{detail:ev})" in line
