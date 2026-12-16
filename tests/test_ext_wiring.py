"""EXTENSIONS P2 — wiring code extensions into the body. Written first.
SPEC_extensions.md §5.2 (tools through the safety gate), §5.6 (hooks), §7."""
import asyncio
import json
from datetime import datetime
from pathlib import Path

import pytest

from harness import extensions as ex
from harness import ext_runtime as rt
from harness import knock_policy, last_word, tools

ROOT = Path(__file__).resolve().parent.parent
WIN = {"body_id": "b1", "os": "windows", "name": "desk"}
DEF = {"description": "Say something.", "input_schema": {"type": "object", "properties": {}}}


def _code(root, code, tools_=("say",), hooks=()):
    d = root / "extensions" / "voice"
    d.mkdir(parents=True, exist_ok=True)
    (d / "extension.py").write_text(code, encoding="utf-8")
    (d / "extension.json").write_text(json.dumps({
        "name": "voice", "version": "1.0.0", "title": "Voice", "description": "t", "kind": "code",
        "body_min": "0.0.0", "contributes": {"layers": [], "routines": [], "tools": list(tools_),
                                             "routes": [], "hooks": list(hooks)},
        "keyring_slots": [], "requires": []}), encoding="utf-8")
    ex.approve(root, "voice", body=WIN)


SAY = "def register(ctx):\n    ctx.tool('say', %r, lambda i: 'said', tier=%r)\n"


@pytest.fixture(autouse=True)
def _reset(tmp_path_factory):
    yield
    rt.reload(tmp_path_factory.mktemp("empty"), body=WIN)  # leave no extension loaded


def test_extension_tools_are_offered_to_the_mind(tmp_path):
    _code(tmp_path, SAY % (DEF, "green"))
    rt.reload(tmp_path, body=WIN)
    names = [t["name"] for t in tools.visible_tool_definitions()]
    assert "say" in names and "run_shell" in names
    assert names.count("say") == 1


def test_no_extensions_tools_list_unchanged(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_STEWARD_DREAMER", "1")  # else thread_close is hidden too
    rt.reload(tmp_path, body=WIN)
    # Key-gated core abilities (council, images) are not extensions: they show
    # when the environment holds a key, so leave them out of the comparison.
    abilities = {t["name"] for t in tools._ABILITY_TOOL_DEFINITIONS}
    seen = [t["name"] for t in tools.visible_tool_definitions() if t["name"] not in abilities]
    assert seen == [t["name"] for t in tools.TOOL_DEFINITIONS]


def test_execute_tool_dispatches_to_the_extension(tmp_path):
    _code(tmp_path, SAY % (DEF, "green"))
    rt.reload(tmp_path, body=WIN)
    assert asyncio.run(tools.execute_tool("say", {})) == "said"


def test_knock_turns_never_reach_extension_tools():
    assert knock_policy.withheld("knock-visitor", "say", {})


def test_agent_gates_red_extension_tools():
    src = (ROOT / "harness" / "agent.py").read_text(encoding="utf-8")
    i = src.index('ext_runtime.current().tier(tool_name) == "red"')
    window = src[i:i + 2500]
    assert "_ask(" in window and "[BLOCKED]" in window


def test_agent_fires_turn_end_but_not_for_knocks():
    src = (ROOT / "harness" / "agent.py").read_text(encoding="utf-8")
    assert '"on_turn_end"' in src
    i = src.index('"on_turn_end"')
    assert "is_knock_channel" in src[i - 1500:i + 500]


def test_boot_loads_extensions_and_fires_on_boot():
    main = (ROOT / "main.py").read_text(encoding="utf-8")
    sched = (ROOT / "harness" / "scheduler.py").read_text(encoding="utf-8")
    assert "ext_runtime" in main and "reload(" in main
    assert '"on_boot"' in sched and '"on_goodnight"' in sched


def test_last_word_gives_extensions_a_bounded_goodbye(tmp_path, monkeypatch):
    calls = []

    class _R:
        def fire_sync(self, event, *a, timeout=2.0):
            calls.append((event, timeout))
    monkeypatch.setattr(rt, "current", lambda: _R())
    monkeypatch.setattr(last_word, "_close_chroma", lambda: None)

    class _M:
        def append_daily_log(self, e):
            pass

    class _A:
        memory = _M()

    class _S:
        pending_wake = None
    last_word.on_termination("SIGTERM", _A(), _S(), datetime(2026, 10, 6, 12, 0, 0))
    assert calls and calls[0][0] == "on_termination" and calls[0][1] <= 2.0


def test_tower_approve_and_disable_reload_the_runtime(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    from harness import body_identity as bi
    me = bi.body_info(tmp_path)
    d = tmp_path / "extensions" / "voice"
    d.mkdir(parents=True)
    (d / "extension.py").write_text(SAY % (DEF, "green"), encoding="utf-8")
    (d / "extension.json").write_text(json.dumps({
        "name": "voice", "version": "1.0.0", "title": "Voice", "description": "t", "kind": "code",
        "body_min": "0.0.0", "contributes": {"layers": [], "routines": [], "tools": ["say"], "routes": [], "hooks": []},
        "keyring_slots": [], "requires": []}), encoding="utf-8")
    from tower.app import create_tower
    c = create_tower(agent=None, scheduler=None).test_client()
    assert c.post("/api/extensions/voice/approve").status_code == 200
    assert rt.current().has_tool("say")
    assert c.post("/api/extensions/voice/disable").status_code == 200
    assert not rt.current().has_tool("say")


def test_runtime_generation_moves_on_reload(tmp_path):
    g = rt.generation()
    rt.reload(tmp_path, body=WIN)
    assert rt.generation() == g + 1


def test_agent_refreshes_its_tools_when_extensions_reload(tmp_path):
    # Review finding 2026-10-06: the agent built self.tools ONCE at construction,
    # before main.py loaded extensions; extension tools were never offered, and
    # approving one in the Lodge changed nothing until a restart.
    from harness import agent as ag

    class _Fake:
        tools = []
        _tools_gen = -1
    f = _Fake()
    _code(tmp_path, SAY % (DEF, "green"))
    rt.reload(tmp_path, body=WIN)
    tl = ag.GaladrielAgent._current_tools(f)
    assert "say" in [t["name"] for t in tl]
    assert tl[-1].get("cache_control")  # still one cache breakpoint at the end
    assert ag.GaladrielAgent._current_tools(f) is tl  # no rebuild without a reload
    src = (ROOT / "harness" / "agent.py").read_text(encoding="utf-8")
    assert "tools=self.tools" not in src and src.count("self._current_tools()") >= 2
