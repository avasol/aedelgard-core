"""Each rhythm rides its own shape of the system prompt.

The Dreamer is the mind off duty, so it keeps the mind's persona (the soul
layer) and the prompt it has in conversation. The Steward is a separate office:
it is introduced by its own short persona, and the mind's identity and project
context are left out of its prompt. The Constitution and the root line ride
every turn, whatever a shape says.

The shape is set for one turn only, through a context variable, so a
conversation running at the same moment never sees it.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from harness import memory as memory_mod
from harness import steward_dreamer as sd
from harness.memory import MemoryManager

SOUL = "I am Galadriel-of-the-test, and this sentence is my voice."


def _memory(tmp_path: Path) -> MemoryManager:
    cfg, mem = tmp_path / "config", tmp_path / "memory"
    cfg.mkdir(exist_ok=True)
    mem.mkdir(exist_ok=True)
    (cfg / "SOUL.md").write_text(SOUL, encoding="utf-8")
    return MemoryManager(config_dir=str(cfg), memory_dir=str(mem))


def _with_shape(shape, fn):
    token = memory_mod.PROMPT_SHAPE.set(shape)
    try:
        return fn()
    finally:
        memory_mod.PROMPT_SHAPE.reset(token)


def test_in_conversation_the_prompt_carries_the_soul_and_no_steward(tmp_path):
    text = _memory(tmp_path).build_stable_text()
    assert SOUL in text
    assert "# The Steward" not in text


def test_the_steward_is_introduced_as_its_own_office_without_the_minds_identity(tmp_path):
    mm = _memory(tmp_path)
    base = mm.build_stable_text()
    text = _with_shape(sd.prompt_shape("steward"), mm.build_stable_text)

    assert SOUL not in text
    assert "# The Steward" in text and "bookkeeper" in text.lower()
    off = _with_shape(sd.prompt_shape("steward"), mm._excluded_prompt_layers)
    assert {"soul", "project_context", "extensions", "armory_index"} <= off
    for kept in ("memory", "scars", "skills_index", "body_truths", "daily_context"):
        assert kept not in off, f"the Steward needs {kept} to do its checks"
    # The doctrine above the soul is untouched: same opening, same Constitution.
    assert text.split("# The Steward")[0] == base.split(SOUL)[0]


def test_the_dreamer_keeps_the_persona_and_the_whole_conversational_prompt(tmp_path):
    mm = _memory(tmp_path)
    assert sd.prompt_shape("reflection") is None
    assert _with_shape(sd.prompt_shape("reflection"), mm.build_stable_text) == mm.build_stable_text()


def test_no_shape_can_drop_the_constitution_or_the_root_line(tmp_path):
    mm = _memory(tmp_path)
    base = mm.build_stable_text()
    greedy = {"exclude": ("constitution", "root_line", "soul"), "persona": None}
    text = _with_shape(greedy, mm.build_stable_text)
    assert text == base.replace("\n\n---\n\n" + SOUL, "")
    assert _with_shape(greedy, mm._excluded_prompt_layers) == {"soul"}


def test_the_shape_lasts_one_silent_turn_and_a_conversation_never_sees_it(tmp_path):
    from harness.scheduler import Scheduler
    cfg, mem = tmp_path / "config", tmp_path / "memory"
    cfg.mkdir()
    mem.mkdir()
    seen = {}

    async def respond(prompt, channel_id="default", progress=None, origin="user"):
        seen[channel_id] = memory_mod.PROMPT_SHAPE.get()
        await asyncio.sleep(0.05)          # a conversation turn overlaps here
        seen[channel_id + ":late"] = memory_mod.PROMPT_SHAPE.get()
        return "books balance"

    agent = SimpleNamespace(model="m", tools=[], palace=None, journal=None, respond=respond,
                            memory=SimpleNamespace(config_dir=str(cfg), memory_dir=str(mem), palace=None))
    sched = Scheduler(agent, config_dir=str(cfg), memory_dir=str(mem))

    async def conversation():
        await asyncio.sleep(0.01)
        return await respond("hello", channel_id="tower")

    async def both():
        await asyncio.gather(sched._send_agent_silent("[SYSTEM:STEWARD] x", "steward"),
                             conversation(),
                             sched._send_agent_silent("[SYSTEM:REFLECTION] y", "reflection"))
        return memory_mod.PROMPT_SHAPE.get()

    after = asyncio.run(both())
    assert seen["steward"] == seen["steward:late"] == sd.prompt_shape("steward")
    assert seen["tower"] is None and seen["tower:late"] is None
    assert seen["reflection"] is None
    assert after is None


def test_the_panel_says_what_each_rhythm_is_sent(tmp_path):
    from harness import rhythms_panel
    from harness.scheduler import Scheduler
    cfg, mem = tmp_path / "config", tmp_path / "memory"
    cfg.mkdir()
    mem.mkdir()
    (tmp_path / "aedelsten-catalogue.json").write_text(json.dumps({"models": []}), encoding="utf-8")
    agent = SimpleNamespace(model="m", tools=[], palace=None, journal=None,
                            provider=SimpleNamespace(name="anthropic"),
                            memory=SimpleNamespace(config_dir=str(cfg), memory_dir=str(mem), palace=None))
    sched = Scheduler(agent, config_dir=str(cfg), memory_dir=str(mem))
    by = {r["key"]: r for r in rhythms_panel.panel(sched, tmp_path)["rhythms"]}

    steward, dreamer = by["steward"]["sent"], by["dreamer"]["sent"]
    assert steward["persona"] == "its own"
    assert "Identity & voice" in steward["left_out"] and "Project context" in steward["left_out"]
    assert "Constitution" in steward["included"] and "Identity & voice" not in steward["included"]
    assert dreamer["persona"] == "the mind's"
    assert dreamer["left_out"] == [] and "Identity & voice" in dreamer["included"]
