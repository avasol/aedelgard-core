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

import asyncio
import concurrent.futures
import functools
import logging
import threading

log = logging.getLogger("aedelgard.palace.io")

LOCK = threading.RLock()
_installed = False

# PART 5 — THE STARVED DEFAULT POOL (2026-12-14). asyncio's default executor is
# `min(32, cpu+4)` threads (6 on a 2-vCPU body) and httpx resolves DNS through
# it. Six palace calls that time out abandon six worker threads blocked on
# LOCK, the default pool is gone, and outbound brain calls die of
# ConnectTimeout. Palace work gets its OWN bounded pool so it can never starve
# the socket/DNS path that has nothing to do with the palace.
PALACE_EXECUTOR_MAX_WORKERS = 4
_executor: concurrent.futures.ThreadPoolExecutor | None = None
_executor_lock = threading.Lock()


def get_executor() -> concurrent.futures.ThreadPoolExecutor:
    """The palace-only thread pool (created once, recreated if it was shut down)."""
    global _executor
    with _executor_lock:
        if _executor is None or getattr(_executor, "_shutdown", False):
            _executor = concurrent.futures.ThreadPoolExecutor(
                max_workers=PALACE_EXECUTOR_MAX_WORKERS,
                thread_name_prefix="palace-io",
            )
        return _executor


async def to_thread(fn, /, *args, **kwargs):
    """Await *fn* on the palace executor (never on asyncio's default pool)."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        get_executor(), functools.partial(fn, *args, **kwargs))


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


def _unify_palace_db_lock() -> None:
    """Unify MemPalace >= 3.12's per-DB ``palace_db_lock`` with ``LOCK``.

    THE WOUND (AB/BA, futex_do_wait): MemPalace 3.12 wraps its own per-DB
    ``threading.RLock`` around Chroma writes (``update``/``upsert``) and THEN
    reaches the Chroma bindings this module locks (order: DB then PALACE),
    while every ``@locked`` caller of ours takes PALACE first and enters that
    DB lock second. Two orders in one process is a permanent deadlock the
    moment a write and a health read overlap. Pointing ``_lock_for_key`` — and
    every key already cached in ``_locks`` — at this module's single
    re-entrant ``LOCK`` collapses both orders into one lock, including
    references mempalace imported by value. Best effort and idempotent:
    MemPalace < 3.12 has no such module and simply skips; a changed shape logs
    loudly and never raises.
    """
    try:
        from mempalace.backends import _inproc_sqlite as _inproc
    except Exception:
        return  # MemPalace < 3.12: no per-DB palace lock exists to unify
    try:
        _inproc._lock_for_key = lambda _key: LOCK
        registry = getattr(_inproc, "_registry_lock", None)
        locks = getattr(_inproc, "_locks", None)
        if registry is not None and isinstance(locks, dict):
            with registry:  # rewrite what was cached before we were called
                for key in list(locks):
                    locks[key] = LOCK
    except Exception as e:
        log.error("palace lock NOT unified with mempalace's palace_db_lock "
                  "(%s: %s): an AB/BA palace deadlock is possible",
                  type(e).__name__, e)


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
    # Part 0: runs on EVERY call (idempotent, cheap) so a MemPalace that cached
    # a per-DB lock before we were imported is still rewritten onto LOCK.
    _unify_palace_db_lock()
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
