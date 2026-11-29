"""THE LEAST PRIVILEGE (KIN stage 3, 2026-09-30): knock turns are read-only.
Unit tests on the policy + proof through the real agent loop that a withheld
tool never reaches execute_tool."""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from harness import knock_policy as kp
from test_max_tokens_recovery import _end_turn_response, _mk_agent, _run


@pytest.mark.parametrize("tool", ["run_shell", "write_file", "toolshed", "palace_add_drawer",
                                  "palace_kg_add", "palace_supersede_drawer", "memory_log",
                                  "compass_set", "palace_diary_write"])
def test_writes_and_execution_withheld_on_knock(tool):
    assert "[WITHHELD]" in kp.withheld("knock-galadriel", tool, {})


@pytest.mark.parametrize("tool", sorted(kp.READ_TOOLS))
def test_reads_allowed_on_knock(tool):
    assert kp.withheld("knock-galadriel", tool, {"path": r"C:\src\x\README.md"}) is None


def test_live_channels_untouched():
    for ch in ("tower", "default", "reflection", "knockout", None):
        assert kp.withheld(ch, "run_shell", {"command": "x"}) is None


@pytest.mark.parametrize("path", [
    r"C:\Users\alice\AppData\Roaming\Aedelgard\.env", "/home/alice/aedelgard/.env",
    r"C:\x\.env.bak.20260704", r"C:\x\prod.env", "/data/config/kin/identity.key",
    r"C:\Users\alice\AppData\Roaming\Aedelgard\config\kin\peers.json", "/x/keyring.enc",
    r"C:\x\CONFIG\KIN\anything.txt", "/x/.local-keyring-secret"])
def test_secret_paths_withheld_even_for_read_file(path):
    assert kp.is_secret_path(path)
    assert "[WITHHELD]" in kp.withheld("knock-galadriel", "read_file", {"path": path})


@pytest.mark.parametrize("path", [r"C:\src\aedelgard-body\harness\kinlink.py",
                                  "/home/alice/aedelgard/docs/env.md", r"C:\x\config\SOUL.md",
                                  r"C:\x\environment.txt"])
def test_ordinary_paths_readable(path):
    assert not kp.is_secret_path(path)


def _tool_use_response(name, inputs, tid="t1"):
    r = MagicMock(); r.stop_reason = "tool_use"
    b = MagicMock(); b.type = "tool_use"; b.name = name; b.input = inputs; b.id = tid
    b.model_dump = lambda **k: {"type": "tool_use", "id": tid, "name": name, "input": inputs}
    r.content = [b]; return r


def _agent_on(channel):
    agent, _ = _mk_agent(history_len=2)
    agent.conversations[channel] = []
    agent._halted_turns, agent._turn_plans, agent.working_dir = set(), {}, None
    agent._ledger = lambda *a, **k: None
    agent.provider = MagicMock()
    agent.provider.complete = AsyncMock(side_effect=[
        _tool_use_response("run_shell", {"command": "whoami"}), _end_turn_response("done")])
    return agent


@pytest.mark.parametrize("channel,runs", [("knock-galadriel", False), ("tower", True)])
def test_agent_loop_never_executes_a_withheld_tool(channel, runs):
    agent = _agent_on(channel)
    with patch("harness.agent.execute_tool", new=AsyncMock(return_value="ran")) as ex, \
         patch("harness.agent.classify_command", return_value="green"):
        _run(agent, channel, msg="please run whoami")
    assert ex.await_count == (1 if runs else 0)
    sent = str(agent.provider.complete.await_args_list[-1])
    assert ("[WITHHELD]" in sent) is (not runs)
