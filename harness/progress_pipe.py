"""PROGRESS PIPES — one event, two accepted call shapes.

The body hands cascade events (``tool_start``, ``tool_done``, ``thinking``,
``text`` …) to *whatever* callable the caller passed as ``progress``. Two shapes
exist in the wild and both are legitimate:

* **positional** — a pipe that receives the whole event dict:
  ``def _progress(ev)`` (the Tower's SSE stream, the Edge relay) or
  ``seen.append`` (a plain list, in tests);
* **keyword** — a pipe that receives the event's fields:
  ``async def emit(**ev)`` (approval emitters, scripted witnesses).

``agent._emit_progress`` called positionally — the production shape every caller
in the Tower and the Edge depends on — so a keyword-only pipe silently received
*nothing*: the emitter swallows pipe failures by design (presentation must not
break the mind), and the event vanished behind a DEBUG line nobody reads.

``deliver`` accepts both. The positional call is tried first (it is the shape
that ships); only a ``TypeError`` falls back to keywords, and a pipe that fails
for its own reasons still reaches the caller's own guard, so honest failure is
never hidden behind the retry.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

log = logging.getLogger("aedelgard.progress_pipe")


def deliver(progress: Callable | None, event: dict[str, Any]) -> Any:
    """Hand ``event`` to ``progress`` in whichever shape that pipe accepts.

    Returns whatever the pipe returned (a coroutine for async pipes — the caller
    awaits it), or ``None`` when there is no pipe. Raises only what the pipe
    itself raises for reasons other than its call signature.
    """
    if progress is None:
        return None
    try:
        return progress(event)
    except TypeError:
        log.debug("progress pipe takes event fields, not the event dict")
        return progress(**event)
