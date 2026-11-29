"""THE LONG TIDE — 1-hour prompt cache on Anthropic (docs/SPEC_cache_ttl.md).

Pure helpers: read the configured cache TTL and stamp every ephemeral cache
breakpoint with it, on deep copies, leaving the original objects untouched.
"""
import copy
import os

_EPHEMERAL = {"type": "ephemeral"}


def ttl():
    """Return the cache TTL to stamp, or None for the old 5-minute behaviour."""
    value = os.environ.get("AEDELGARD_CACHE_TTL")
    if value is None or value == "1h":
        return "1h"
    return None


def _stamp_in_place(obj, ttl_value):
    """Rewrite every cache_control equal to {'type': 'ephemeral'} in obj."""
    if isinstance(obj, list):
        for item in obj:
            _stamp_in_place(item, ttl_value)
    elif isinstance(obj, dict):
        cc = obj.get("cache_control")
        if isinstance(cc, dict) and cc == _EPHEMERAL:
            obj["cache_control"] = {"type": "ephemeral", "ttl": ttl_value}
        for key, value in obj.items():
            if key != "cache_control":
                _stamp_in_place(value, ttl_value)


def apply(system, tools, messages, ttl_value):
    """Deep-copy system/tools/messages and stamp ephemeral breakpoints.

    With ttl_value None the three inputs are returned unchanged (same objects).
    None tools/messages pass through as None.
    """
    if ttl_value is None:
        return system, tools, messages
    system_out = copy.deepcopy(system)
    tools_out = copy.deepcopy(tools) if tools is not None else None
    messages_out = copy.deepcopy(messages) if messages is not None else None
    for part in (system_out, tools_out, messages_out):
        if part is not None:
            _stamp_in_place(part, ttl_value)
    return system_out, tools_out, messages_out
