"""Layer A: schema-driven coercion of tool inputs at the dispatch boundary.

OpenAI-family models (and compatible routers) occasionally emit numeric or
boolean tool arguments as JSON strings, e.g. ``{"k": "5"}`` or
``{"include_stale": "true"}``. The tool bodies and the libraries beneath them
expect real ints/floats/bools, so a stringified value either crashes deep in a
tool (a confusing ``TypeError``) or silently misbehaves.

This module coerces ONLY the scalar shapes whose JSON identity is unambiguous —
integer, number, boolean — as declared by the tool's own ``input_schema``. A
value that cannot be coerced safely is not guessed at: it is returned as a
clean ``[error]`` string the model can read and correct, rather than raising
through the dispatch boundary.

The coercion is deliberately strict:

* integer — a real ``int`` (never ``bool``) or a stripped, base-10 digit string.
  ``""``, ``"5.5"``, ``"five"``, ``"1_0"`` and booleans are rejected.
* number — a finite ``int``/``float`` (never ``bool``) or a stripped string that
  parses to a finite float. ``nan``, ``inf``/``-inf`` and non-numeric text are
  rejected.
* boolean — a real ``bool`` or a stripped, case-insensitive ``"true"``/``"false"``.
"""
from __future__ import annotations

import math

__all__ = ["coerce_tool_inputs"]


def _coerce_integer(value):
    """Return a real int, or raise ValueError if the value is not one."""
    if isinstance(value, bool):
        raise ValueError("boolean is not an integer")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("empty string is not an integer")
        digits = text[1:] if text[0] in "+-" else text
        # Strict base-10: rejects "5.5", "five", "1_0", "0x10" and Unicode
        # oddities that int() might otherwise accept or fail on inconsistently.
        if not (digits.isascii() and digits.isdigit()):
            raise ValueError("not a base-10 integer")
        return int(text, 10)
    raise ValueError("not an integer")


def _coerce_number(value):
    """Return a finite int/float, or raise ValueError."""
    if isinstance(value, bool):
        raise ValueError("boolean is not a number")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("non-finite number")
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("empty string is not a number")
        try:
            number = float(text)
        except (ValueError, TypeError):
            raise ValueError("not a number") from None
        if not math.isfinite(number):
            raise ValueError("non-finite number")
        return number
    raise ValueError("not a number")


def _coerce_boolean(value):
    """Return a real bool, or raise ValueError."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text == "true":
            return True
        if text == "false":
            return False
    raise ValueError("not a boolean")


_COERCERS = {
    "integer": _coerce_integer,
    "number": _coerce_number,
    "boolean": _coerce_boolean,
}


def coerce_tool_inputs(name, inputs, definitions):
    """Coerce a tool call's scalar inputs against its declared schema.

    Returns ``(inputs, None)`` on success (``inputs`` a new dict when anything
    changed) or ``(inputs, error_string)`` when a value cannot be coerced. The
    error string is what the dispatcher should return verbatim — the tool is
    never invoked with a value that failed coercion.
    """
    if not isinstance(inputs, dict):
        return inputs, None
    # Later definitions win, matching visible_tool_definitions' ordering where
    # extension definitions are appended after the built-in ones.
    by_name = {}
    for definition in definitions or ():
        if isinstance(definition, dict) and definition.get("name"):
            by_name[definition["name"]] = definition
    definition = by_name.get(name)
    if definition is None:
        return inputs, None
    schema = definition.get("input_schema")
    if not isinstance(schema, dict):
        return inputs, None
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return inputs, None

    coerced = dict(inputs)
    for key, prop in properties.items():
        if key not in coerced:
            continue
        value = coerced[key]
        if value is None:
            continue
        if not isinstance(prop, dict):
            continue
        expected = prop.get("type")
        coercer = _COERCERS.get(expected)
        if coercer is None:
            continue
        try:
            coerced[key] = coercer(value)
        except (ValueError, TypeError):
            return inputs, (
                f"[error] {name}: parameter '{key}' expects {expected}, "
                f"got {value!r}"
            )
    return coerced, None
