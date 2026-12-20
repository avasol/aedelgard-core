"""THE SHELF — rare tools ride only after more_tools switches them on (2026-12-20).

Run: python -m pytest tests/test_tool_shelf.py -q   (no network, no API spend)
"""
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import tools  # noqa: E402
from harness.agent import MindAgent as Agent  # noqa: E402
from harness.prompt_assembly import _build_cached_tools  # noqa: E402


def _names(defs):
    return [t["name"] for t in defs]


def test_rare_tools_are_shelved_and_more_tools_names_them():
    defs = tools.advertised_tool_definitions()
    names = _names(defs)
    for shelved in ("look", "notarize", "palace_taxonomy", "toolshed"):
        assert shelved not in names
    more = defs[-1]
    assert more["name"] == "more_tools"
    enum = more["input_schema"]["properties"]["names"]["items"]["enum"]
    assert {"look", "notarize", "palace_taxonomy", "toolshed"} <= set(enum)
    assert "look (see a local image)" in more["description"]
    # Everyday tools still ride every call.
    for kept in ("run_shell", "plan", "read_file", "palace_search", "palace_add_drawer"):
        assert kept in names


def test_shelved_tools_stay_available_and_executable():
    available = _names(tools.visible_tool_definitions())
    assert "look" in available and "notarize" in available


def test_enabled_tools_ride_and_more_tools_leaves_when_none_left():
    names = _names(tools.advertised_tool_definitions({"look"}))
    assert "look" in names and "more_tools" in names
    every = {t["name"] for t in tools.visible_tool_definitions()} & set(tools.ON_DEMAND_TOOLS)
    names = _names(tools.advertised_tool_definitions(every))
    assert "more_tools" not in names


def test_open_shelved_tools_valid_and_unknown():
    on, text = tools.open_shelved_tools(["look"])
    assert on == {"look"} and "look" in text
    on, text = tools.open_shelved_tools(["run_shell", "nope"], already={"look"})
    assert on == {"look"}
    assert "Not available: run_shell, nope" in text and "notarize" in text


def test_more_tools_opens_for_this_turn_only():
    agent = Agent.__new__(Agent)
    agent._running_channels = {"t1": "tower", "t2": "tower"}
    out = asyncio.run(agent._execute_tool_haltable("t1", "more_tools", {"names": ["look"]}))
    assert "look" in out
    assert "look" in _names(agent._current_tools("t1"))
    assert "look" not in _names(agent._current_tools("t2"))
    assert agent._current_tools("t1")[-1].get("cache_control")


def test_palace_search_no_longer_offers_hall():
    ps = next(t for t in tools.TOOL_DEFINITIONS if t["name"] == "palace_search")
    assert "hall" not in ps["input_schema"]["properties"]


def test_shelf_saves_prompt():
    full = len(json.dumps(tools.visible_tool_definitions(), ensure_ascii=False))
    sent = len(json.dumps(_build_cached_tools(), ensure_ascii=False))
    assert full - sent > 1500
