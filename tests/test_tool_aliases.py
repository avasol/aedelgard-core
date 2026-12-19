"""ONE TOOL, TWO ROADS: the folded tools map back to the names the gate, the
ledger and the executors know, and nothing else is touched."""
from __future__ import annotations

from harness.compass_navigator import _tool_use_names
from harness.tool_aliases import canonical
from harness.tools import TOOL_DEFINITIONS


def test_folded_tools_are_not_advertised():
    names = {t["name"] for t in TOOL_DEFINITIONS}
    assert {"palace_retire_drawer", "compass_clear", "run_command"}.isdisjoint(names)
    assert {"palace_supersede_drawer", "compass_set", "run_shell"} <= names
    for name in ("palace_supersede_drawer", "compass_set", "run_shell"):
        tool = next(t for t in TOOL_DEFINITIONS if t["name"] == name)
        assert set(tool["input_schema"]["required"]) <= {"old_query"}


def test_supersede_without_new_content_retires():
    call = {"old_query": "old port", "reason": "moved", "drawer_id": "d1",
            "effective_date": "2026-12-01", "topic": "net", "new_content": "  "}
    assert canonical("palace_supersede_drawer", call) == (
        "palace_retire_drawer",
        {"old_query": "old port", "reason": "moved", "drawer_id": "d1", "effective_date": "2026-12-01"})
    keep = {"old_query": "old port", "new_content": "port 8080"}
    assert canonical("palace_supersede_drawer", keep) == ("palace_supersede_drawer", keep)


def test_compass_set_clear_closes_and_counts_as_a_clear():
    assert canonical("compass_set", {"clear": True, "reason": "done"}) == ("compass_clear", {"reason": "done"})
    assert canonical("compass_set", {"name": "x", "clear": False}) == ("compass_set", {"name": "x", "clear": False})
    msg = {"role": "assistant", "content": [
        {"type": "tool_use", "id": "t1", "name": "compass_set", "input": {"clear": True}}]}
    assert "compass_clear" in _tool_use_names(msg)


def test_plain_calls_pass_through():
    assert canonical("run_shell", {"command": "ls"}) == ("run_shell", {"command": "ls"})
    assert canonical("read_file", {"path": "a"}) == ("read_file", {"path": "a"})
