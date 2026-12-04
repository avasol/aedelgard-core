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

``wake-up`` is the one exception: it is a single indexed read out of
``chroma.sqlite3``, so it is answered HERE by ``palace_wakeup.build_curated_l1``
without importing ``mempalace.cli`` at all (no chromadb, no embedding model, no
CLI startup inside a subprocess a prompt build waits for). A palace without a
``chroma.sqlite3`` still falls through to the CLI, byte for byte as before.

Runnable as a script (``python harness/palace_worker.py``) or, on the frozen
body, via the Shell's existing ``--run-mcp <mind_root> <server>`` script mode.
"""

import json
import sys
from pathlib import Path


def _wakeup_module():
    """``palace_wakeup`` for every way this module can be executed.

    Three entry points reach this function, and only the first has a package:

    1. **package import** (``import harness.palace_worker``): ``__package__`` is
       ``harness``, so ``from . import palace_wakeup`` is the one correct import.
    2. **frozen ``--run-mcp <mind_root> <server>``** (AppImage / .dmg / .msix):
       ``packaging/common/shell.py`` runs the worker via
       ``runpy.run_path(worker, run_name="__main__")``, which leaves
       ``__package__ == ""`` and puts **mind_root** (``<root>``, NOT
       ``<root>/harness``) on ``sys.path``. The module is reachable there as
       ``harness.palace_wakeup``; if the shell did not put mind_root on the path
       we add it ourselves from this file's own location.
    3. **direct script** (``python harness/palace_worker.py``): ``__package__``
       is empty here too, but ``sys.path[0]`` is ``harness/`` — not the repo
       root — so ``palace_wakeup`` is a bare top-level module and neither the
       relative import nor ``harness.*`` can be used.
    """
    if globals().get("__package__"):
        from . import palace_wakeup

        return palace_wakeup
    try:  # (3) script mode: harness/ is on sys.path
        import palace_wakeup
    except ImportError:  # (2) frozen --run-mcp: only mind_root is on sys.path
        mind_root = str(Path(__file__).resolve().parents[1])
        if mind_root not in sys.path:
            sys.path.insert(0, mind_root)
        from harness import palace_wakeup
    return palace_wakeup


def _wing_of(args: list) -> str | None:
    """Parse the optional ``--wing W`` out of a wake-up args list."""
    wing = None
    i = 1
    while i < len(args):
        if args[i] == "--wing" and i + 1 < len(args):
            wing = args[i + 1]
            i += 2
        else:
            i += 1
    return wing


def _stdout(message: str) -> None:
    """Write to stdout, best-effort (a windowed bundle may have no console)."""
    try:
        stream = sys.stdout
        if stream is None:
            return
        stream.write(message.rstrip("\n") + "\n")
        stream.flush()
    except Exception:
        pass


def run(request: dict) -> None:
    """Answer a single request, then return.

    ``request`` is ``{"args": [...], "palace": "/abs/path"}``. A ``wake-up``
    against a palace that HAS a ``chroma.sqlite3`` is answered from the curated
    L1 generator and returns here — the mempalace CLI is never imported on that
    path. Everything else is the CLI, imported here (not at module import time)
    so tests can substitute a fake module and so cold startup stays cheap.
    """
    args = list(request.get("args") or [])
    palace = request.get("palace")
    if palace and args and args[0] == "wake-up":
        if Path(palace, "chroma.sqlite3").is_file():
            text = _wakeup_module().build_curated_l1(palace, wing=_wing_of(args))
            _stdout(text)
            return
    from mempalace.cli import main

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
