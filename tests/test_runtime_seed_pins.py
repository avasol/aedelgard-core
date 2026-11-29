"""SPEC_runtime_seed.md §1 — the SHIPPED pins carry the drone tools (planner-owned: made green by
running packaging/runtime_mirror.py against requirements-drone-tools.lock, never by a drone)."""
from harness import runtime as rt

BASE = "https://aedelgard-minds.s3.eu-north-1.amazonaws.com/runtimes/tools/"


def test_shipped_pins_carry_pytest_and_its_dependencies_on_our_mirror():
    tools = rt.load_pins().get("tools") or []
    names = {t["name"] for t in tools}
    assert {"pytest", "pluggy", "iniconfig", "packaging", "colorama"} <= names
    for t in tools:
        assert t["url"] == BASE + t["filename"].replace("+", "%2B"), t
        assert t["filename"].endswith("-none-any.whl") and "py3" in t["filename"], t
        assert len(t["sha256"]) == 64 and t["size"] > 0
