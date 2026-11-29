"""THE WAYMARKS (v0.21.20): the per-turn visible checklist.

apply_plan_op is pure — list in, (list, result) out — so the whole surface
tests without an agent, a network, or a browser."""

from harness.tools import apply_plan_op, TOOL_DEFINITIONS


def test_tool_is_advertised():
    defs = {t["name"]: t for t in TOOL_DEFINITIONS}
    assert "plan" in defs
    assert defs["plan"]["input_schema"]["required"] == ["op"]


def test_set_creates_checklist():
    items, out = apply_plan_op([], {"op": "set", "items": ["one", "two", "three"]})
    assert len(items) == 3
    assert all(not i["done"] for i in items)
    assert "0/3 done" in out


def test_set_requires_items():
    items, out = apply_plan_op([], {"op": "set", "items": []})
    assert items == [] and "requires" in out


def test_check_by_index_and_text():
    items, _ = apply_plan_op([], {"op": "set", "items": ["alpha", "beta"]})
    items, out = apply_plan_op(items, {"op": "check", "item": 1})
    assert items[0]["done"] and "1/2 done" in out
    items, out = apply_plan_op(items, {"op": "check", "item": "beta"})
    assert items[1]["done"] and "2/2 done" in out


def test_check_by_substring():
    items, _ = apply_plan_op([], {"op": "set", "items": ["deploy the site"]})
    items, _ = apply_plan_op(items, {"op": "check", "item": "deploy"})
    assert items[0]["done"]


def test_check_bad_ref_leaves_list_untouched():
    items, _ = apply_plan_op([], {"op": "set", "items": ["only"]})
    items2, out = apply_plan_op(items, {"op": "check", "item": 9})
    assert items2 == items and "No item matches" in out


def test_note_attaches_and_renders():
    items, _ = apply_plan_op([], {"op": "set", "items": ["a", "b"]})
    items, out = apply_plan_op(items, {"op": "note", "item": 2, "text": "skipped — not needed"})
    assert items[1]["note"] == "skipped — not needed"
    assert "skipped" in out


def test_check_before_set():
    items, out = apply_plan_op([], {"op": "check", "item": 1})
    assert items == [] and "op=set first" in out


def test_unknown_op():
    _, out = apply_plan_op([], {"op": "uncheck"})
    assert "Unknown op" in out
