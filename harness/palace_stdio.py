"""UTF-8 + LF plumbing for the palace subprocess pipes.

Every memory operation runs in ``palace_worker.py`` as a separate OS process, so
the parent must fix the child's stream encoding itself: a Windows locale (or an
inherited ambient env var) gives the worker ``PYTHONIOENCODING=cp1252`` and a CRLF
pipe, which mojibakes every non-ASCII character (``å``/``ä``/``ö`` -> U+FFFD once
the parent decodes strictly as UTF-8) and doubles line endings once the result is
written back out through a text-mode stream.

These two helpers live here rather than in ``harness/palace.py`` so that file —
already locked at its line ceiling by ``harness/code_health.py`` — only needs a
one-line import. ``_run_mempalace`` is re-exported as ``palace._run_mempalace``.
"""
from __future__ import annotations

import asyncio
import json
import os


def _lf(text: str) -> str:
    """Normalize CRLF/CR to LF — one line ending, whatever the child wrote."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


async def _run_mempalace(args: list[str], timeout: int) -> tuple[int, str, str]:
    """Run a mempalace operation, returning (returncode, stdout, stderr).

    The operation ALWAYS runs in a separate OS process (``palace_worker.py`` via
    ``palace._mempalace_worker_command()``) — there is deliberately NO in-process
    route, so a memory operation can never keep running inside the viewport / GUI
    process after its timeout. The request is written to the worker's stdin as
    JSON, stdin is closed, and the output is awaited with *timeout*.

    The child is spawned with ``subprocess.Popen`` and driven from a worker
    thread (``asyncio.to_thread``) rather than ``create_subprocess_exec``: a task
    whose FIRST await is ``create_subprocess_exec`` and that is cancelled during
    loop shutdown wedges the event loop in ``select`` forever (reproduced
    minimally, independent of palace logic).

    On timeout OR cancellation the child is killed and waited on (synchronously)
    before the timeout/cancel is re-raised, so no orphan holds the palace lock.
    `args` excludes the program name (e.g. ["mine", "/path", "--wing", "agent"]).
    """
    # Imported here, not at module scope: `harness.palace` imports this module.
    import subprocess as _subprocess

    from .palace import _mempalace_worker_command, _palace_path, _reap_process_sync

    request = json.dumps({"args": list(args), "palace": _palace_path()}).encode("utf-8")
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = getattr(_subprocess, "CREATE_NO_WINDOW", 0)
    # The ambient env may carry PYTHONIOENCODING=cp1252 (a Windows locale, or a
    # parent that exported it); the worker must always speak UTF-8 on its pipes.
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    proc = _subprocess.Popen(
        _mempalace_worker_command(),
        stdin=_subprocess.PIPE,
        stdout=_subprocess.PIPE,
        stderr=_subprocess.PIPE,
        env=env,
        **kw,
    )
    try:
        # communicate() writes the request, closes stdin, and reads to EOF —
        # all inside a worker thread, so the event loop is never blocked and a
        # teardown-cancellation cannot wedge it.
        out, err = await asyncio.wait_for(
            asyncio.to_thread(proc.communicate, request), timeout=timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        # wait_for cancels only the AWAIT, not the child. Contain the operation
        # to this one call — no orphan holding the palace lock.
        _reap_process_sync(proc)
        raise
    # Decode as UTF-8 explicitly: the child is told to emit UTF-8 whatever the
    # ambient locale says, and CRLF from a Windows pipe is folded back to LF.
    return (proc.returncode,
            _lf(out.decode("utf-8", errors="replace")),
            _lf(err.decode("utf-8", errors="replace")))
