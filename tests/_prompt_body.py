"""A small synthetic body for the prompt-manager tests: real MemoryManager,
real prompt trace, a Tower around it. Nothing here touches a real data root."""
from __future__ import annotations

import datetime
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

TOOLS = [{"name": "palace_search", "description": "Search the memory palace.",
          "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}}},
         {"name": "read_file", "description": "Read a file from disk.",
          "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}}}]


def make_body(prefix="ae-prompt-"):
    os.environ["PALACE_WAKE_UP_INJECT"] = "0"
    root = Path(tempfile.mkdtemp(prefix=prefix))
    for d in ("config", "memory", "skills"):
        (root / d).mkdir()
    (root / "config" / "SOUL.md").write_text("# Soul\n\nI am a test mind, curious and plain-spoken.\n", encoding="utf-8")
    (root / "config" / "MEMORY.md").write_text("User Name: Tester\n\nThey like short answers.\n", encoding="utf-8")
    (root / "config" / "CORE.md").write_text("Companion: Tester. Wants brevity.\n", encoding="utf-8")
    (root / "skills" / "walk.md").write_text("# Skill: walk\n\n**Purpose:** one foot before the other\n", encoding="utf-8")
    today = datetime.datetime.now()
    for back in (0, 1):
        day = (today - datetime.timedelta(days=back)).strftime("%Y-%m-%d.md")
        (root / "memory" / day).write_text(f"\n- **09:00:** entry {back}\n", encoding="utf-8")
    from harness.memory import MemoryManager
    return root, MemoryManager(str(root / "config"), str(root / "memory"))


def trace(memory, n=3):
    """Write n traced calls with provider usage, as the agent loop would."""
    from harness.prompt_trace import trace_call
    for i in range(n):
        usage = SimpleNamespace(input_tokens=2, cache_read_input_tokens=9000 + 100 * i,
                                cache_creation_input_tokens=0 if i else 4000, output_tokens=300)
        trace_call(str(memory.memory_dir), channel="tower", turn_id="t1", seq=i + 1, model="test-model",
                   system_blocks=memory.build_system_blocks(volatile_tail=True),
                   messages=[{"role": "user", "content": "hello " * 400}],
                   response=SimpleNamespace(usage=usage, stop_reason="end_turn"), tools=TOOLS)


def make_tower(traced=3):
    from harness import prefix_fingerprint
    from tower.app import create_tower
    root, memory = make_body()
    if traced:
        trace(memory, traced)
    agent = MagicMock()
    agent.memory = memory
    agent._running_turns = set()
    agent.tools = TOOLS
    agent._current_tools = lambda: TOOLS
    agent.context_window = 200000
    agent._prefix_fp = prefix_fingerprint.fingerprint(memory.build_system_blocks(volatile_tail=True))
    app = create_tower(agent=agent, scheduler=None)
    return root, memory, app.test_client()
