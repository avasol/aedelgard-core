"""Request inspector hook for capturing turns (D2)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from harness.prompt_studio import RequestInspector


def maybe_capture_turn(
    data_root: str | Path,
    system_blocks: list[dict[str, Any]],
    messages: list[dict[str, Any]],
    model: str,
    provider_response: dict[str, Any],
    now: float | None = None,
) -> bool:
    """Attempt to capture a turn if the inspector is armed.

    Args:
        data_root: Root data directory for persistence.
        system_blocks: Assembled system blocks (assembly trace).
        messages: Conversation messages (adapter output).
        model: Model identifier.
        provider_response: Provider response (provider ack).
        now: Optional timestamp for deterministic testing.

    Returns:
        True if a capture was recorded, False otherwise.
    """
    if now is None:
        now = time.time()

    inspector = RequestInspector(data_root)
    state = inspector.get_state(now=now)

    if not state.get("armed", False):
        return False

    # Build the three evidence levels from the provided data
    assembly_trace = {"system_blocks": system_blocks}
    adapter_output = {"messages": messages, "model": model}
    provider_ack = dict(provider_response)

    inspector.record_turn(assembly_trace, adapter_output, provider_ack, now=now)
    return True