"""Drone assignment projection (N3c).

Trusted in-memory view of background-drone assignment lifecycle, backed by the
durable N3b ``TaskStore``. Transitions are persisted FIRST, then reflected in
memory; a persistence failure never updates memory and marks the projection
unavailable (fail closed). After ``configure()`` the poll path
(``projection()``/``next_action()``) reads memory only — never disk.

This module never raises out of ``configure``/``open``/``advance``.
"""
import logging
import threading

from . import next_action as _next_action
from . import task_lifecycle

log = logging.getLogger(__name__)

_LOCK = threading.Lock()

# Module-level state. ``_records`` maps id -> {id, conversation, phase}; the
# projection exposes only {id, phase}.
_STORE = None
_RECORDS = {}
_CONFIGURED = False
_AVAILABLE = False


def configure(root):
    """Build/recover a TaskStore at ``root`` and load its records into memory.

    ``configure(None)`` resets to unconfigured (unavailable, empty). Records
    already ``completed`` at load are excluded from the projection. NEVER
    raises: any failure leaves the projection unavailable and touches nothing.
    """
    global _STORE, _RECORDS, _CONFIGURED, _AVAILABLE
    if root is None:
        with _LOCK:
            _STORE = None
            _RECORDS = {}
            _CONFIGURED = False
            _AVAILABLE = False
        return
    # Idempotent while a live projection exists: recreating a consumer (e.g. the
    # Tower app) must never discard assignments the body already holds. Callers
    # that want a different root reset first with ``configure(None)``.
    with _LOCK:
        if _AVAILABLE:
            return
    try:
        store = task_lifecycle.TaskStore(root)
        store.recover()
        loaded = {}
        for record in store.records():
            if record["phase"] == "completed":
                continue
            loaded[record["id"]] = {"id": record["id"],
                                    "conversation": record["conversation"],
                                    "phase": record["phase"]}
    except Exception as exc:
        log.warning("Drone assignments could not be configured: %s", exc)
        with _LOCK:
            _STORE = None
            _RECORDS = {}
            _CONFIGURED = True
            _AVAILABLE = False
        return
    with _LOCK:
        _STORE = store
        _RECORDS = loaded
        _CONFIGURED = True
        _AVAILABLE = True


def _known_conversation(task_id):
    record = _RECORDS.get(task_id)
    if isinstance(record, dict):
        return record.get("conversation") or "unknown"
    return "unknown"


def _transition(task_id, phase):
    """Persist one transition, then update memory. Returns True/False, never raises."""
    global _AVAILABLE
    with _LOCK:
        store = _STORE
        if store is None:
            log.warning("Drone assignment transition ignored (unconfigured): %s", task_id)
            return False
        conversation = _known_conversation(task_id)
        try:
            store.put(task_id, conversation, phase)
        except Exception as exc:
            log.warning("Drone assignment transition failed for %s -> %s: %s",
                        task_id, phase, exc)
            _AVAILABLE = False
            return False
        _RECORDS[task_id] = {"id": task_id, "conversation": conversation,
                             "phase": phase}
        return True


def open(task_id, conversation):
    """Persist a background job as running, then reflect it. Never raises."""
    if not isinstance(conversation, str) or not conversation:
        conversation = "unknown"
    global _AVAILABLE
    with _LOCK:
        store = _STORE
        if store is None:
            log.warning("Drone assignment open ignored (unconfigured): %s", task_id)
            return False
        try:
            store.put(task_id, conversation, "running")
        except Exception as exc:
            log.warning("Drone assignment open failed for %s: %s", task_id, exc)
            _AVAILABLE = False
            return False
        _RECORDS[task_id] = {"id": task_id, "conversation": conversation,
                             "phase": "running"}
        return True


def advance(task_id, phase):
    """Persist a transition reusing the task's known conversation. Never raises."""
    return _transition(task_id, phase)


def answer_waiting():
    """The user's answer settles every ``waiting_user`` assignment.

    Advances each such record to ``completed`` and returns the count of records
    actually advanced. Never raises; returns 0 when unconfigured.
    """
    try:
        with _LOCK:
            ids = [tid for tid, record in _RECORDS.items()
                   if record.get("phase") == "waiting_user"]
        count = 0
        for tid in ids:
            if _transition(tid, "completed"):
                count += 1
        return count
    except Exception as exc:
        log.warning("Drone assignments answer_waiting failed: %s", exc)
        return 0


def projection():
    """Copies of {id, phase} only; memory-only after configure."""
    with _LOCK:
        return [{"id": record["id"], "phase": record["phase"]}
                for record in _RECORDS.values()]


def available():
    with _LOCK:
        return bool(_AVAILABLE)


def next_action():
    """The N3a resolver over the in-memory projection; fails closed."""
    try:
        return _next_action.resolve_next_action(projection(), available=available())
    except Exception as exc:
        log.warning("Drone assignment next_action failed: %s", exc)
        return dict(_next_action._UNKNOWN,
                    counts=dict.fromkeys(_next_action.PHASES, 0))
