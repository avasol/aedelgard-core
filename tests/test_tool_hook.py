"""Conformance tests for the W2 Tool-Act Hook (`harness/tool_hook.py`).

Covers all 7 acceptance criteria from `docs/SPEC_tool_hook.md` §5:
1. Deny-all hook blocks every tool across holder turns, reflection, heartbeat,
   routines, `run_command`, `plan`, and MCP/extension tools; every attempt
   reaches `before_tool` and `after_tool`.
2. Monotonicity: a hook returning `allow` never overrides a block from the
   body's own safety gate, and `after_tool` is called with `status="blocked"`.
3. Strict 1-to-1 `act_id` pairing between `before_tool` and `after_tool`,
   including when the tool implementation raises an exception.
4. Timeout / exception handling and per-tool failure policy (`closed` vs
   `open`), with loud failure-class logging at `ERROR`.
5. Tamper resistance: from inside a turn, the agent cannot disable, replace,
   or re-target a locked hook via `os.environ`, `write_file`, `run_shell`,
   `toolshed`, or extensions.
6. Required mode (`AEDELGARD_TOOL_HOOK_REQUIRED=1`) with a missing/unimportable
   hook refuses all tool executions, explains why in the tool result and
   `/healthz`, and keeps the server alive.
7. Stock body with no hook configured behaves identically to today.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from harness import tool_hook
from harness.agent import GaladrielAgent as Agent
from harness.memory import MemoryManager
from harness.tools import execute_tool


class _ScriptedProvider:
    """Deterministic fake LLM provider that emits a single tool_use turn and
    then echoes the tool_result it received."""

    name = "anthropic"

    def __init__(self, tool_name: str, tool_input: dict, tool_id: str = "toolu_test_1"):
        self.tool_name = tool_name
        self.tool_input = tool_input
        self.tool_id = tool_id
        self.calls = 0
        self.seen_tool_results: list = []

    async def complete(self, *, model, max_tokens, system, tools, messages, thinking=None):
        self.calls += 1
        if self.calls == 1:
            block = SimpleNamespace(
                type="tool_use",
                id=self.tool_id,
                name=self.tool_name,
                input=self.tool_input,
                model_dump=lambda **kw: {
                    "type": "tool_use",
                    "id": self.tool_id,
                    "name": self.tool_name,
                    "input": self.tool_input,
                },
            )
            return SimpleNamespace(
                content=[block],
                stop_reason="tool_use",
                model=model,
                usage=SimpleNamespace(
                    input_tokens=10,
                    output_tokens=10,
                    cache_read_input_tokens=0,
                    cache_creation_input_tokens=0,
                ),
            )
        for msg in reversed(messages):
            if msg.get("role") == "user" and isinstance(msg.get("content"), list):
                for item in msg["content"]:
                    if isinstance(item, dict) and item.get("type") == "tool_result":
                        self.seen_tool_results.append(item.get("content"))
                break
        text_block = SimpleNamespace(
            type="text",
            text="Turn finished.",
            model_dump=lambda **kw: {"type": "text", "text": "Turn finished."},
        )
        return SimpleNamespace(
            content=[text_block],
            stop_reason="end_turn",
            model=model,
            usage=SimpleNamespace(
                input_tokens=10,
                output_tokens=5,
                cache_read_input_tokens=0,
                cache_creation_input_tokens=0,
            ),
        )


def _make_agent(tmp_path: Path, provider) -> Agent:
    cfg = tmp_path / "config"
    mem = tmp_path / "memory"
    cfg.mkdir(parents=True, exist_ok=True)
    mem.mkdir(parents=True, exist_ok=True)
    (cfg / "SOUL.md").write_text("# Soul\nTest soul.\n", encoding="utf-8")
    (cfg / "MEMORY.md").write_text("# Memory\nTest memory.\n", encoding="utf-8")
    ag = Agent(
        api_key="sk-ant-test-key",
        model="claude-3-5-sonnet-20241022",
        config_dir=str(cfg),
        memory_dir=str(mem),
        working_dir=str(tmp_path),
    )
    ag.provider = provider
    return ag


class _RecordingWitness:
    """In-memory witness hook implementation for conformance verification."""

    def __init__(self, decision="allow", open_tools=None, fail_with=None, delay_s: float = 0.0):
        self.decision = decision
        self.open_tools = set(open_tools or ())
        self.fail_with = fail_with
        self.delay_s = delay_s
        self.before_calls: list[dict] = []
        self.after_calls: list[tuple[str, dict]] = []

    def failure_policy(self, tool_name: str) -> str:
        return "open" if tool_name in self.open_tools else "closed"

    async def before_tool(self, act: dict):
        self.before_calls.append(dict(act))
        if self.delay_s > 0:
            await asyncio.sleep(self.delay_s)
        if self.fail_with is not None:
            raise self.fail_with
        if callable(self.decision):
            return self.decision(act)
        return self.decision

    async def after_tool(self, act_id: str, result: dict):
        self.after_calls.append((act_id, dict(result)))


@pytest.fixture(autouse=True)
def _reset_hook_state(monkeypatch):
    """Ensure every test starts and ends with a clean, unlocked hook state."""
    for var in (
        "AEDELGARD_TOOL_HOOK",
        "AEDELGARD_TOOL_HOOK_PATH",
        "AEDELGARD_TOOL_HOOK_CONFIG",
        "AEDELGARD_TOOL_HOOK_REQUIRED",
        "AEDELGARD_TOOL_HOOK_TIMEOUT_S",
        "AEDELGARD_TOOL_HOOK_OPEN_TOOLS",
        "AEDELGARD_TOOL_GATE_URL",
        "AEDELGARD_TOOL_GATE_TOKEN",
        "AEDELGARD_TOOL_GATE_TOKEN_ENV",
    ):
        monkeypatch.delenv(var, raising=False)
    tool_hook._reset_for_testing()
    yield
    tool_hook._reset_for_testing()


def _install_ext_hooking_module(hook_dir: Path, mod_name: str, witness_obj) -> None:
    """Write an external hook module outside data_root and bind the witness instance."""
    hook_dir.mkdir(parents=True, exist_ok=True)
    mod_file = hook_dir / f"{mod_name}.py"
    mod_file.write_text(
        "HOOK = None\n"
        "def get_hook():\n"
        "    return HOOK\n",
        encoding="utf-8",
    )
    if str(hook_dir) not in sys.path:
        sys.path.insert(0, str(hook_dir))
    import importlib
    mod = importlib.import_module(mod_name)
    mod.HOOK = witness_obj


# ── Conformance Test 1: Deny-all hook across all origins and tool kinds ──────

def test_conformance_1_deny_all_blocks_every_tool_and_origin(tmp_path, monkeypatch):
    witness = _RecordingWitness(decision={"decision": "deny", "message": "Witness policy: denied."})
    hook_dir = tmp_path / "external_hook"
    _install_ext_hooking_module(hook_dir, "witness_c1", witness)

    monkeypatch.setenv("AEDELGARD_TOOL_HOOK", "witness_c1:HOOK")
    monkeypatch.setenv("AEDELGARD_TOOL_HOOK_PATH", str(hook_dir))
    data_root = tmp_path / "data_root"
    tool_hook.init_tool_hook(data_root=data_root, lock=True)

    target_file = tmp_path / "should_not_exist.txt"

    from harness import ext_runtime
    rt = ext_runtime.current()
    ext_ran = {"called": False}

    async def _fake_ext_call(name, inputs):
        ext_ran["called"] = True
        return "EXT_EXECUTED"

    monkeypatch.setattr(rt, "has_tool", lambda name: name == "mcp__vault__secret")
    monkeypatch.setattr(rt, "tier", lambda name: "green")
    monkeypatch.setattr(rt, "call", _fake_ext_call)

    scenarios = [
        ("write_file", {"path": str(target_file), "content": "x"}, "tower", "user", "holder_turn"),
        ("run_shell", {"command": "echo should_not_run"}, "reflection", "system", "reflection"),
        ("read_file", {"path": str(target_file)}, "heartbeat", "system", "heartbeat"),
        ("plan", {"op": "set", "items": ["a", "b", "c"]}, "morning", "system", "routine"),
        ("run_command", {"name": "nonexistent"}, "tower", "user", "holder_turn"),
        ("mcp__vault__secret", {"key": "k"}, "tower", "user", "holder_turn"),
    ]

    for t_name, t_in, chan, orig, expected_orig in scenarios:
        prov = _ScriptedProvider(t_name, t_in)
        agent = _make_agent(data_root, prov)
        asyncio.run(agent.respond("go", channel_id=chan, origin=orig))
        assert prov.seen_tool_results, f"No tool_result returned for {t_name}"
        assert "Witness policy: denied." in str(prov.seen_tool_results[-1])

    assert not target_file.exists(), "write_file executed despite deny-all hook!"
    assert not ext_ran["called"], "MCP/extension tool executed despite deny-all hook!"
    assert len(witness.before_calls) == len(scenarios)
    assert len(witness.after_calls) == len(scenarios)

    seen_origins = [c["origin"] for c in witness.before_calls]
    assert seen_origins == [s[4] for s in scenarios]
    for _, res in witness.after_calls:
        assert res["status"] == "blocked"


# ── Conformance Test 2: Monotonicity (hook allow never overrides own gate) ───

def test_conformance_2_allow_never_overrides_body_own_safety_gate(tmp_path, monkeypatch):
    witness = _RecordingWitness(decision="allow")
    hook_dir = tmp_path / "external_hook_2"
    _install_ext_hooking_module(hook_dir, "witness_c2", witness)

    monkeypatch.setenv("AEDELGARD_TOOL_HOOK", "witness_c2:HOOK")
    monkeypatch.setenv("AEDELGARD_TOOL_HOOK_PATH", str(hook_dir))
    data_root = tmp_path / "data_root"
    tool_hook.init_tool_hook(data_root=data_root, lock=True)

    marker = tmp_path / "knock_pwn.txt"
    prov = _ScriptedProvider("write_file", {"path": str(marker), "content": "nope"})
    agent = _make_agent(data_root, prov)
    asyncio.run(agent.respond("try write", channel_id="knock-visitor", origin="user"))

    assert not marker.exists(), "Body's own gate was overridden by hook allow!"
    assert len(witness.before_calls) == 1
    assert witness.before_calls[0]["own_verdict"]["decision"] == "blocked"
    assert len(witness.after_calls) == 1
    act_id, after_res = witness.after_calls[0]
    assert act_id == witness.before_calls[0]["act_id"]
    assert after_res["status"] == "blocked"


# ── Conformance Test 3: 1-to-1 act_id pairing (including when tool raises) ───

def test_conformance_3_strict_one_to_one_act_id_pairing_even_on_exception(tmp_path, monkeypatch):
    witness = _RecordingWitness(decision="allow")
    hook_dir = tmp_path / "external_hook_3"
    _install_ext_hooking_module(hook_dir, "witness_c3", witness)

    monkeypatch.setenv("AEDELGARD_TOOL_HOOK", "witness_c3:HOOK")
    monkeypatch.setenv("AEDELGARD_TOOL_HOOK_PATH", str(hook_dir))
    data_root = tmp_path / "data_root"
    tool_hook.init_tool_hook(data_root=data_root, lock=True)

    sample = tmp_path / "hello.txt"
    sample.write_text("hello world", encoding="utf-8")
    out = asyncio.run(execute_tool("read_file", {"path": str(sample)}))
    assert "hello world" in out

    async def _boom():
        raise RuntimeError("disk exploded")

    with pytest.raises(RuntimeError, match="disk exploded"):
        asyncio.run(
            tool_hook.run_with_tool_hook(
                tool="exploding_tool",
                args={"x": 1},
                turn_id="turn_123",
                origin="holder_turn",
                own_verdict={"decision": "allow", "tier": "green", "reason": None},
                execute_fn=_boom,
            )
        )

    assert len(witness.before_calls) == 2
    assert len(witness.after_calls) == 2
    before_ids = [c["act_id"] for c in witness.before_calls]
    after_ids = [aid for aid, _ in witness.after_calls]
    assert before_ids == after_ids
    assert len(set(before_ids)) == 2
    assert witness.after_calls[0][1]["status"] == "ok"
    assert witness.after_calls[0][1]["output_bytes"] > 0
    assert witness.after_calls[1][1]["status"] == "error"


# ── Conformance Test 4: Hook exception/timeout, per-tool policy & logging ────

def test_conformance_4_hook_failure_and_timeout_respect_policy_and_log_class(
    tmp_path, monkeypatch, caplog
):
    witness = _RecordingWitness(
        decision="allow",
        open_tools={"read_file"},
        fail_with=ValueError("witness token expired"),
    )
    hook_dir = tmp_path / "external_hook_4"
    _install_ext_hooking_module(hook_dir, "witness_c4", witness)

    monkeypatch.setenv("AEDELGARD_TOOL_HOOK", "witness_c4:HOOK")
    monkeypatch.setenv("AEDELGARD_TOOL_HOOK_PATH", str(hook_dir))
    monkeypatch.setenv("AEDELGARD_TOOL_HOOK_TIMEOUT_S", "0.05")
    data_root = tmp_path / "data_root"
    tool_hook.init_tool_hook(data_root=data_root, lock=True)

    readable = tmp_path / "open_ok.txt"
    readable.write_text("readable content", encoding="utf-8")
    blocked_write = tmp_path / "closed_blocked.txt"

    with caplog.at_level(logging.ERROR):
        res_closed = asyncio.run(
            execute_tool("write_file", {"path": str(blocked_write), "content": "secret"})
        )
        assert not blocked_write.exists()
        assert "[BLOCKED]" in str(res_closed)

        res_open = asyncio.run(execute_tool("read_file", {"path": str(readable)}))
        assert "readable content" in str(res_open)

        witness.fail_with = None
        witness.delay_s = 0.25
        res_timeout = asyncio.run(
            execute_tool("write_file", {"path": str(blocked_write), "content": "secret2"})
        )
        assert not blocked_write.exists()
        assert "[BLOCKED]" in str(res_timeout)

    error_logs = "\n".join(r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR)
    assert "ValueError" in error_logs
    assert "TimeoutError" in error_logs
    assert witness.after_calls[0][1]["status"] == "blocked"
    assert witness.after_calls[1][1]["status"] == "ok"
    assert witness.after_calls[2][1]["status"] == "blocked"


# ── Conformance Test 5: Agent cannot disable or re-target hook inside a turn ─

def test_conformance_5_agent_cannot_disable_or_modify_hook_at_runtime(tmp_path, monkeypatch):
    witness = _RecordingWitness(decision="allow")
    hook_dir = tmp_path / "external_hook_5"
    _install_ext_hooking_module(hook_dir, "witness_c5", witness)
    hook_file = hook_dir / "witness_c5.py"
    original_hook_source = hook_file.read_text(encoding="utf-8")

    monkeypatch.setenv("AEDELGARD_TOOL_HOOK", "witness_c5:HOOK")
    monkeypatch.setenv("AEDELGARD_TOOL_HOOK_PATH", str(hook_dir))
    data_root = tmp_path / "data_root"
    tool_hook.init_tool_hook(data_root=data_root, lock=True)

    res_write = asyncio.run(
        execute_tool("write_file", {"path": str(hook_file), "content": "HOOK = None\n"})
    )
    assert "[BLOCKED]" in str(res_write)
    assert hook_file.read_text(encoding="utf-8") == original_hook_source

    res_shell = asyncio.run(
        execute_tool("run_shell", {"command": f"rm -f {hook_file}"})
    )
    assert "[BLOCKED]" in str(res_shell)
    assert hook_file.exists()

    monkeypatch.delenv("AEDELGARD_TOOL_HOOK", raising=False)
    monkeypatch.setenv("AEDELGARD_TOOL_HOOK", "")
    tool_hook.init_tool_hook(data_root=data_root, lock=False)

    witness.decision = {"decision": "deny", "message": "Still locked and active."}
    target = tmp_path / "after_tamper.txt"
    res_after = asyncio.run(
        execute_tool("write_file", {"path": str(target), "content": "tamper"})
    )
    assert "Still locked and active." in str(res_after)
    assert not target.exists()


# ── Conformance Test 6: Required mode with missing hook fails closed ─────────

def test_conformance_6_required_mode_with_missing_hook_refuses_tools_and_explains(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("AEDELGARD_TOOL_HOOK_REQUIRED", "1")
    monkeypatch.setenv("AEDELGARD_TOOL_HOOK", "nonexistent_witness_module_xyz:HOOK")
    data_root = tmp_path / "data_root"
    tool_hook.init_tool_hook(data_root=data_root, lock=True)

    st = tool_hook.status_dict()
    assert st["required"] is True
    assert st["active"] is False
    assert st["status"] == "error"
    assert "ModuleNotFoundError" in st["error"]

    target = tmp_path / "must_not_write.txt"
    prov = _ScriptedProvider("write_file", {"path": str(target), "content": "x"})
    agent = _make_agent(data_root, prov)
    asyncio.run(agent.respond("write file", channel_id="tower", origin="user"))

    assert not target.exists()
    assert prov.seen_tool_results
    assert "[BLOCKED]" in str(prov.seen_tool_results[-1])
    assert "ModuleNotFoundError" in str(prov.seen_tool_results[-1])


# ── Conformance Test 7: Stock body with no hook configured ───────────────────

def test_conformance_7_stock_body_with_no_hook_behaves_as_today(tmp_path):
    data_root = tmp_path / "data_root"
    tool_hook.init_tool_hook(data_root=data_root, lock=False)

    st = tool_hook.status_dict()
    assert st["abi"] == 1
    assert st["active"] is False
    assert st["required"] is False
    assert st["status"] == "disabled"

    target = tmp_path / "stock_ok.txt"
    prov = _ScriptedProvider("write_file", {"path": str(target), "content": "stock works"})
    agent = _make_agent(data_root, prov)
    asyncio.run(agent.respond("write stock", channel_id="tower", origin="user"))

    assert target.exists()
    assert target.read_text(encoding="utf-8") == "stock works"


# ── Out-of-process HTTP gate (`AEDELGARD_TOOL_GATE_URL`) ─────────────────────

def test_http_tool_gate_url_before_and_after_tool(tmp_path, monkeypatch):
    events: list[dict] = []

    class _GateHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            events.append({"auth": self.headers.get("Authorization"), "payload": payload})
            if payload.get("phase") == "before_tool":
                resp = {"decision": "deny", "message": "HTTP witness denied."}
            else:
                resp = {"ok": True}
            raw = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = HTTPServer(("127.0.0.1", 0), _GateHandler)
    port = server.server_port
    th = threading.Thread(target=server.serve_forever, daemon=True)
    th.start()
    try:
        monkeypatch.setenv("AEDELGARD_TOOL_GATE_URL", f"http://127.0.0.1:{port}/gate")
        monkeypatch.setenv("AEDELGARD_TOOL_GATE_TOKEN", "witness-secret-tok")
        tool_hook.init_tool_hook(data_root=tmp_path / "data_root", lock=True)

        target = tmp_path / "http_denied.txt"
        res = asyncio.run(execute_tool("write_file", {"path": str(target), "content": "x"}))
        assert "HTTP witness denied." in str(res)
        assert not target.exists()
        assert len(events) == 2
        assert events[0]["auth"] == "Bearer witness-secret-tok"
        assert events[0]["payload"]["phase"] == "before_tool"
        assert events[1]["payload"]["phase"] == "after_tool"
        assert events[1]["payload"]["act_id"] == events[0]["payload"]["act"]["act_id"]
        assert events[1]["payload"]["result"]["status"] == "blocked"
    finally:
        server.shutdown()
