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

import contextlib
import importlib
import json
import os
import sys
from pathlib import Path

# ``AEDELGARD_COMPUTE_HALLWAYS`` opt-in values that re-enable the hallways pass.
_HALLWAYS_OPT_IN = ("1", "true", "yes")

# Modules that may hold the ``compute_hallways_for_wing`` the miner calls. Both
# are patched because a caller may reach it as ``miner.<name>`` (module-level
# ``from .hallways import ...``) or via the hallways module itself.
_HALLWAYS_MODULES = ("mempalace.miner", "mempalace.hallways")


def _no_hallways(wing: str, col=None, **kwargs) -> list:
    """No-op stand-in for ``compute_hallways_for_wing`` — always finds nothing."""
    return []


@contextlib.contextmanager
def _suppress_incremental_hallways():
    """Skip the O(N^2) hallway recompute for the duration of one ``mine`` run.

    mempalace 3.8.0's ``miner._mine_impl()`` calls ``compute_hallways_for_wing``
    at the end of EVERY mine — including a one-file incremental mine — which
    paginates the whole collection (``col.get(limit=5000, offset=...)``) and
    times out on 100k+ drawer palaces. Inside this context the function becomes
    a no-op returning ``[]`` on every module that defines it, so the miner's call
    is cheap and returns nothing to write.

    Best-effort by design: a missing ``mempalace.miner``/``mempalace.hallways``
    (older mempalace, a fake CLI in tests, a stripped body) is simply skipped.
    Originals are restored UNCONDITIONALLY in ``finally`` — including when the
    CLI raises or calls ``sys.exit()`` — so no later command in this process
    inherits the stub.
    """
    saved = []
    try:
        for name in _HALLWAYS_MODULES:
            try:
                module = importlib.import_module(name)
            except Exception:  # absent module / not a package / broken import
                continue
            original = getattr(module, "compute_hallways_for_wing", None)
            if original is None:
                continue
            saved.append((module, original))
            try:
                module.compute_hallways_for_wing = _no_hallways
            except Exception:
                saved.pop()
        yield
    finally:
        for module, original in reversed(saved):
            try:
                module.compute_hallways_for_wing = original
            except Exception:
                pass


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
    return _sibling("palace_wakeup")


def _sibling(name: str):
    """Import harness module *name* in all three entry points described above."""
    if globals().get("__package__"):
        return importlib.import_module(f".{name}", __package__)
    try:  # (3) script mode: harness/ is on sys.path
        return importlib.import_module(name)
    except ImportError:  # (2) frozen --run-mcp: only mind_root is on sys.path
        mind_root = str(Path(__file__).resolve().parents[1])
        if mind_root not in sys.path:
            sys.path.insert(0, mind_root)
        return importlib.import_module(f"harness.{name}")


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
    """Write LF-only UTF-8 bytes to stdout, best-effort (a bundle may have no console).

    A piped Windows stdout is cp1252 + CRLF: a text-mode write mojibakes every
    non-ASCII character (a-umlaut etc. becomes U+FFFD once the parent decodes
    strictly as UTF-8) and turns each LF into CRLF. Writing UTF-8 bytes to
    ``stream.buffer`` skips BOTH text-layer translations. Streams without
    ``.buffer`` (StringIO, some test doubles) keep the plain text write.
    """
    try:
        stream = sys.stdout
        if stream is None:
            return
        text = message.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n") + "\n"
        buf = getattr(stream, "buffer", None)
        if buf is None:
            stream.write(text)
            stream.flush()
            return
        stream.flush()  # keep text-wrapper bytes ahead of ours
        buf.write(text.encode("utf-8"))
        buf.flush()
    except Exception:
        pass


def run(request: dict) -> None:
    """Answer a single request, then return.

    ``request`` is ``{"args": [...], "palace": "/abs/path"}``. A ``wake-up``
    against a palace that HAS a ``chroma.sqlite3`` is answered from the curated
    L1 generator and returns here — the mempalace CLI is never imported on that
    path. Everything else is the CLI, imported here (not at module import time)
    so tests can substitute a fake module and so cold startup stays cheap.

    A ``mine`` runs inside ``_suppress_incremental_hallways()``: mempalace's
    post-mine ``compute_hallways_for_wing`` (an O(N^2) full-collection scan, even
    for a one-file incremental mine) is neutered for that call and restored
    afterwards, unless ``AEDELGARD_COMPUTE_HALLWAYS=1/true/yes`` opts back in.
    """
    args = list(request.get("args") or [])
    palace = request.get("palace")
    if palace:  # never touch a palace written by a newer memory library
        _sibling("palace_engine").check(palace)
    if palace and args and args[0] == "wake-up":
        if Path(palace, "chroma.sqlite3").is_file():
            text = _wakeup_module().build_curated_l1(palace, wing=_wing_of(args))
            _stdout(text)
            return
    from mempalace.cli import main

    sys.argv = ["mempalace", "--palace", palace, *args]
    # An incremental ``mine`` must not pay the O(N^2) hallway recompute unless
    # the operator explicitly opted back in via AEDELGARD_COMPUTE_HALLWAYS;
    # every other command sees mempalace exactly as it shipped.
    opt_in = os.environ.get("AEDELGARD_COMPUTE_HALLWAYS", "").strip().lower()
    if args and args[0] == "mine" and opt_in not in _HALLWAYS_OPT_IN:
        ctx = _suppress_incremental_hallways()
    else:
        ctx = contextlib.nullcontext()
    with ctx:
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


def _reconfigure_stdio() -> None:
    """Force UTF-8 + LF on the std streams so a cp1252/CRLF Windows pipe is harmless.

    PYTHONIOENCODING=cp1252 (a Windows locale, or an inherited ambient env var)
    would otherwise mojibake every non-ASCII character this worker, or the CLI it
    drives, prints. Best-effort: a missing stream (windowed bundle) or one with no
    reconfigure() is left alone, and a failure never becomes the error it prevents.
    """
    streams = (
        (getattr(sys, "stdin", None), {"encoding": "utf-8"}),
        (getattr(sys, "stdout", None),
         {"encoding": "utf-8", "newline": "\n", "errors": "replace"}),
        (getattr(sys, "stderr", None),
         {"encoding": "utf-8", "newline": "\n", "errors": "replace"}),
    )
    for stream, kwargs in streams:
        try:
            if stream is not None and hasattr(stream, "reconfigure"):
                stream.reconfigure(**kwargs)
        except Exception:
            pass


def main(request: dict | None = None) -> int:
    """Run one request and return an exit code. NEVER lets an exception escape.

    An unhandled exception here is not a log line on a windowed bundle — it is a
    blocking OS dialog. So every failure path is caught, reported on stderr where
    one exists, and turned into a non-zero code the parent can read.
    """
    _reconfigure_stdio()  # before sys.stdin is read: the request itself is UTF-8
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
