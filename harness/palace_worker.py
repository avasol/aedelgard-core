"""Palace worker — runs exactly ONE mempalace CLI command, then exits.

Process isolation for every memory operation: the viewport/GUI process spawns
this module as a separate OS process (see ``harness.palace._run_mempalace``)
so that a mine/wake-up can NEVER keep running inside the GUI process after its
timeout. A timeout or cancellation kills THIS process — the worker and the
mempalace CLI it drives die with it, releasing the palace lock.

The request arrives as JSON on stdin::

    {"args": ["mine", "/batch/dir", ...], "palace": "/abs/path/to/palace"}

The mempalace CLI does NOT honour ``MEMPALACE_PATH``; the palace is always
passed explicitly as ``--palace``.

Runnable as a script (``python harness/palace_worker.py``) or, on the frozen
body, via the Shell's existing ``--run-mcp`` script mode.
"""

import json
import sys


def run(request: dict) -> None:
    """Invoke ``mempalace.cli.main()`` for a single request, then return.

    ``request`` is ``{"args": [...], "palace": "/abs/path"}``. The CLI is
    imported here (not at module import time) so tests can substitute a fake
    module and so cold startup stays cheap.
    """
    from mempalace.cli import main

    args = list(request.get("args") or [])
    palace = request.get("palace")
    sys.argv = ["mempalace", "--palace", palace, *args]
    main()


def _emit(message: str) -> None:
    """Write to stderr, but never let a broken/absent stderr become the error.

    On the frozen Windows bundle the process has NO console: ``sys.stderr`` can
    be ``None`` (PyInstaller ``--windowed``), and a write then raises
    ``OSError: [Errno 22] Invalid argument`` — which is exactly what turned a
    fallback mine-failure into the modal "Failed to execute script 'shell'"
    dialog the user saw (I-028). Best-effort and honest: a message we cannot
    print is not worth crashing over.
    """
    try:
        stream = sys.stderr
        if stream is None:
            return
        stream.write(message.rstrip("\n") + "\n")
        stream.flush()
    except Exception:
        pass


def main(request: dict | None = None) -> int:
    """Run one request and return an exit code. NEVER lets an exception escape.

    An unhandled exception here is not a log line on a windowed bundle — it is a
    blocking OS dialog. So every failure path is caught, reported on stderr where
    one exists, and turned into a non-zero code the parent can read.
    """
    if request is None:
        try:
            request = json.load(sys.stdin)
        except Exception as e:
            _emit(f"palace_worker: could not read request: {e}")
            return 2
    try:
        run(request)
        return 0
    except SystemExit as e:  # the CLI may call sys.exit(); honour the code
        try:
            return int(e.code or 0)
        except Exception:
            return 1
    except BaseException as e:  # noqa: BLE001 — the whole point is to catch all
        import traceback as _tb
        _emit(f"palace_worker: {type(e).__name__}: {e}")
        # The traceback goes to the LOG (debug), never as a bare unhandled
        # exception to a console that may not exist.
        try:
            log = __import__("logging").getLogger("aedelgard.palace_worker")
            log.debug("palace_worker failure", exc_info=True)
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
