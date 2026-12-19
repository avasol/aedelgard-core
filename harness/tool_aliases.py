"""ONE TOOL, TWO ROADS: advertised tools that stand in for two (2026-12-19).

Tool definitions ride every call, so three pairs that did one job each were
folded into one advertised tool apiece:

    palace_supersede_drawer without new_content  -> palace_retire_drawer
    compass_set with clear=true                  -> compass_clear
    run_shell with recipe=<name>                 -> run_command

:func:`canonical` maps such a call back to the old name and input at the top of
the tool loop, so the gate, the ledger, the signals, the chat labels and the
executors keep seeing the names they always saw. The old names stay executable
(history, recipes and tests that call them directly keep working); they are
only no longer advertised.
"""
from __future__ import annotations


def canonical(name: str, inputs) -> tuple[str, dict]:
    """``(name, inputs)`` as the executors know them; unchanged when no alias applies."""
    if not isinstance(inputs, dict):
        return name, inputs
    if name == "palace_supersede_drawer" and not str(inputs.get("new_content") or "").strip():
        keep = ("old_query", "reason", "drawer_id", "effective_date")
        return "palace_retire_drawer", {k: inputs[k] for k in keep if k in inputs}
    if name == "compass_set" and inputs.get("clear") is True:
        return "compass_clear", {k: inputs[k] for k in ("reason",) if k in inputs}
    if name == "run_shell" and str(inputs.get("recipe") or "").strip():
        out = {"name": str(inputs["recipe"]).strip()}
        if "args" in inputs:
            out["args"] = inputs["args"]
        return "run_command", out
    return name, inputs


def canonical_names(blocks) -> frozenset:
    """Canonical tool names of the tool_use blocks in a message's content list."""
    return frozenset(
        canonical(str(b.get("name")), b.get("input") or {})[0]
        for b in blocks or ()
        if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name"))
