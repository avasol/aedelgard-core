"""SPEC_drone.md slice 5.2: conversational rows only.

``flags(row)`` reads an Aedelsten catalogue row and says whether the model can
hold a conversation (``chat``) and whether it can call tools (``tools``).
Missing data means "unknown", and unknown is kept.
"""
from __future__ import annotations

# Feature tags that mark a model as an output-only (non-conversational) model.
_NON_CHAT_FEATURES = ("image_generation", "realtime", "audio", "voice")


def flags(row) -> dict:
    """Return ``{"chat": bool, "tools": bool}`` for a catalogue row."""
    row = row or {}

    purpose = row.get("purpose")
    if isinstance(purpose, str) and purpose and purpose != "text":
        return {"chat": False, "tools": False}

    chat = True
    modality = row.get("modality")
    if isinstance(modality, dict):
        output = modality.get("output")
        if isinstance(output, list) and "text" not in output:
            chat = False
    features = row.get("features")
    if isinstance(features, list):
        if any(f in features for f in _NON_CHAT_FEATURES):
            chat = False

    tools = True
    if isinstance(features, list) and features:
        tools = "tool_use" in features

    return {"chat": chat, "tools": tools}
