"""Layer B — turn-level tool exception isolation.

An unexpected `Exception` raised while a tool executes must cost the *tool*, not
the *turn*. Before this guard existed, a broken tool (a `TypeError` deep inside a
search backend, a `RuntimeError` from an index) escaped
`harness.tool_hook.run_with_tool_hook()` and unwound `GaladrielAgent.respond()`
entirely: no `tool_result` ever reached the model, no `tool_done` event was
emitted, and the turn died mid-flight.

`run_hooked_tool_safe()` is the thin seam the body calls instead:

* it awaits the one choke point (`harness.tool_hook.run_with_tool_hook`), so all
  of W2's behaviour — `before_tool`, monotonicity, approvals, the single
  `after_tool` report — is unchanged;
* it converts a genuine tool exception into the ordinary `(False, message)`
  shape the caller already understands, so the existing `if not _hook_ok:`
  branch appends the `tool_result` error, emits `tool_done`, marks ledger and
  flight `ok=False`, and lets the turn continue;
* it lets `asyncio.CancelledError` (a `BaseException`, never an `Exception`)
  propagate untouched, so cancellation still unwinds the turn.

The tool-hook's own error reporting is preserved because `_run_hooked()` records
`status="error"` and reports it through `after_tool()` *before* the exception
reaches this guard — the witness still learns that the act failed, and the
`act_id` pairing stays 1-to-1.
"""

from __future__ import annotations

import logging
from typing import Any

from harness import tool_hook
from harness.redact import redact_secrets  # THE VEIL

log = logging.getLogger("aedelgard.tool_exec_guard")


def _isolated_message(tool: str, exc: BaseException) -> str:
    """The structured tool_result text the model sees for a failed tool.

    The exception class name is kept so the model can tell a `TypeError` in its
    own arguments from a backend `RuntimeError`, and the detail is carried so it
    can repair the call.

    THE VEIL at the destination: this string becomes the model's `tool_result`
    on the caller's `if not _hook_ok:` path, which does not redact — and a
    raised exception can quote the very secret that broke a provider call. An
    unprintable exception still yields a usable message: presentation must never
    break the mind.
    """
    try:
        message = f"[error] {tool} failed: {type(exc).__name__}: {exc}"
        return redact_secrets(message)[0]
    except Exception:  # noqa: BLE001 - an unprintable exception still gets a message
        return f"[error] {tool} failed: {type(exc).__name__}"


async def run_hooked_tool_safe(*, tool: str, **kwargs: Any) -> tuple[bool, Any]:
    """Run one tool through the tool-hook choke point, isolating any crash.

    Returns `(ran, result)` exactly like `run_with_tool_hook()`. A real tool
    exception becomes `(False, "[error] <tool> failed: <Class>: <detail>")`; the
    exception class name is kept so the caller's blocked/unparsed handling —
    `tool_result`, `tool_done`, `ledger(ok=False)`, `flight.step(ok=False)` —
    treats it as an ordinary failed act and the turn continues.
    """
    try:
        return await tool_hook.run_with_tool_hook(tool=tool, **kwargs)
    except Exception as exc:  # noqa: BLE001 - Layer B: a tool crash is a tool_result
        log.exception(
            "tool exception isolated tool=%s origin=%s turn_id=%s class=%s",
            tool,
            kwargs.get("origin"),
            kwargs.get("turn_id"),
            type(exc).__name__,
        )
        return False, _isolated_message(tool, exc)
