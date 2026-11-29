"""Shared consumer policy for reasoning effort.

Unknown is not unsupported, and a partial upstream list is not an exhaustive
enum. This module is a pure consumer: no disk, no network, no integrations.

``normalize`` turns a catalogue/model row into one provenance-bearing contract;
``options`` is the picker and ``validate_effort`` the runtime gate. Both derive
from the same contract, so the picker can never offer a string the runtime
rejects, and neither silently substitutes a different effort.
"""
from __future__ import annotations

__all__ = ["EFFORT_ENUM", "normalize", "options", "validate_effort"]

#: The only effort strings any endpoint is known to accept.
EFFORT_ENUM = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
_ORDER = {effort: i for i, effort in enumerate(EFFORT_ENUM)}

#: Safe picker default when nothing is attested (unknown is not unsupported).
_DEFAULT_EFFORTS = ("low", "medium", "high")


def _known(values) -> list[str]:
    """Known enum values, deduplicated and in canonical enum order."""
    if not isinstance(values, (list, tuple)):
        return []
    return sorted({v for v in values if isinstance(v, str) and v in _ORDER},
                  key=_ORDER.__getitem__)


def normalize(model_row) -> dict:
    """Return the normalized reasoning contract for one model row.

    Canonical ``reasoning_capabilities`` is preferred; otherwise the legacy
    ``cost_ladder`` is read as partial evidence only. Unknown stays unknown
    (``supported`` is None), never a silent False.
    """
    row = model_row if isinstance(model_row, dict) else {}

    caps = row.get("reasoning_capabilities")
    if isinstance(caps, dict):
        supported = caps.get("supported")
        efforts = caps.get("efforts")
        endpoints = caps.get("endpoints")
        source = caps.get("source")
        return {
            "supported": supported if isinstance(supported, bool) else None,
            "efforts": {
                "values": _known(efforts.get("values") if isinstance(efforts, dict) else []),
                "exhaustive": isinstance(efforts, dict) and efforts.get("exhaustive") is True,
            },
            "endpoints": endpoints if isinstance(endpoints, dict) else {},
            "source": source if isinstance(source, str) else "canonical",
        }

    ladder = row.get("cost_ladder")
    if isinstance(ladder, dict):
        # A positive legacy flag is strict-bool evidence, and partial only: a
        # short ladder is never an exhaustive enum.
        return {
            "supported": True if ladder.get("supports_reasoning") is True else None,
            "efforts": {"values": _known(ladder.get("effort_supported")),
                        "exhaustive": False},
            "endpoints": {},
            "source": "legacy:cost_ladder",
        }

    return {
        "supported": None,
        "efforts": {"values": [], "exhaustive": False},
        "endpoints": {},
        "source": "unknown",
    }


def options(contract) -> list[str]:
    """The effort strings a picker may offer for ``contract``.

    Explicitly unsupported yields nothing; exhaustive yields exactly the known
    declared values; partial or unknown yields the safe defaults unioned with
    the attested known values. Every returned string is runtime-valid.
    """
    supported = contract.get("supported")
    if supported is False:
        return []
    efforts = contract.get("efforts")
    values = efforts.get("values") if isinstance(efforts, dict) else None
    values = values if isinstance(values, list) else []
    if isinstance(efforts, dict) and efforts.get("exhaustive") is True:
        return list(values)
    return sorted(set(_DEFAULT_EFFORTS) | set(values), key=_ORDER.__getitem__)


def validate_effort(contract, effort):
    """Return ``effort`` if the runtime may send it, else raise ``ValueError``.

    ``None`` means "omit", so it passes through untouched. No silent
    substitution ever happens here.
    """
    if effort is None:
        return None
    if not isinstance(effort, str) or effort not in _ORDER:
        raise ValueError(f"unknown reasoning effort: {effort!r}")

    supported = contract.get("supported")
    if supported is False:
        raise ValueError(f"reasoning is explicitly unsupported; refusing {effort!r}")

    efforts = contract.get("efforts")
    if isinstance(efforts, dict) and efforts.get("exhaustive") is True:
        values = efforts.get("values")
        if not isinstance(values, list) or effort not in values:
            raise ValueError(f"{effort!r} is not in the exhaustive effort set")
    return effort
