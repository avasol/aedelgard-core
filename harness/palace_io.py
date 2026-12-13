"""One door to chroma.sqlite3.

THE WOUND (2026-11-30, live body.log: "LOOP STALL ... event loop silent for
1089.9s"). chroma.sqlite3 is a rollback-journal database, so readers and
writers block each other, and a Chroma call that has to wait for a SQLite lock
does NOT release the GIL while it waits. Two consequences, both measured:

  * the lock is held by a plain ``sqlite3`` read in another thread of this
    process (that day: ``/api/palace-stats``). That thread needs the GIL to
    finish its read; Chroma holds the GIL waiting for the read to finish. Every
    Python thread in the body stops, the loop watchdog included.
  * the lock is held by another process (a miner). The body is frozen for as
    long as that process holds it. THIS MODULE DOES NOT CURE THAT CASE.

THE RULE: every thread that touches chroma.sqlite3, through Chroma or through
plain ``sqlite3``, holds ``LOCK`` while it does. Waiting for a ``threading``
lock releases the GIL, so the first case becomes an ordinary short wait.

  * Chroma: ``install_chroma_lock()`` wraps the native bindings once, so every
    Chroma call in the process (the body's and mempalace's alike) takes it,
    and wraps mempalace's client cache, whose rebuild reads with plain sqlite3.
  * plain ``sqlite3``: decorate the function with ``@locked`` or use
    ``with LOCK:``. A new reader that skips this re-opens the wound.

Re-entrant, so a locked function may call Chroma or another locked function.
Never hold it across an ``await`` or a subprocess.
"""
from __future__ import annotations

import functools
import logging
import threading

log = logging.getLogger("aedelgard.palace.io")

LOCK = threading.RLock()
_installed = False


def locked(fn):
    """Run *fn* under the palace lock (for plain functions, never coroutines)."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with LOCK:
            return fn(*args, **kwargs)
    return wrapper


class _LockedBindings:
    """Chroma's native bindings, with every call made under the palace lock."""

    def __init__(self, inner):
        self._inner = inner

    def __getattr__(self, name):
        attr = getattr(self._inner, name)
        return locked(attr) if callable(attr) else attr


def install_chroma_lock() -> None:
    """Route every Chroma native call in this process through ``LOCK``.

    Wraps ``RustBindingsAPI.start`` so each system's bindings are opened under
    the lock (opening writes to chroma.sqlite3) and replaced by a locking
    proxy. Idempotent; never raises: a Chroma whose shape changed logs loudly
    and runs unprotected rather than taking the palace down at import.
    """
    # Every palace open in this process also passes the engine guard: a body
    # must not open a palace written by a newer memory library.
    from .palace_engine import install_guard
    install_guard()
    global _installed
    if _installed:
        return
    try:
        from chromadb.api.rust import RustBindingsAPI
        original_start = RustBindingsAPI.start
    except Exception as e:
        log.error("palace lock NOT installed on Chroma (%s: %s): a Chroma call "
                  "can deadlock against a plain sqlite reader", type(e).__name__, e)
        return

    @functools.wraps(original_start)
    def start(self):
        with LOCK:
            original_start(self)
            self.bindings = _LockedBindings(self.bindings)

    RustBindingsAPI.start = start
    _installed = True
    log.info("palace lock installed on Chroma bindings")
    # mempalace's client cache checks then rebuilds with no lock of its own,
    # and its pre-open safety pass reads chroma.sqlite3 with plain sqlite3.
    try:
        from mempalace.backends.chroma import ChromaBackend
        ChromaBackend._client = locked(ChromaBackend._client)
    except Exception as e:
        log.error("palace lock NOT installed on mempalace's client cache (%s: %s)",
                  type(e).__name__, e)
