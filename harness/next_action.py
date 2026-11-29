"""Pure next-action resolver (N3a).

Consumes trusted lifecycle records only. Returns an authoritative
{state, owner, counts} projection. Fails closed to interrupted/unknown with
all-zero counts on any malformed or unavailable snapshot. Never mutates the
input and never exposes task metadata.
"""

PHASES = (
    "running",
    "queued",
    "result_ready",
    "reviewing",
    "waiting_user",
    "interrupted",
    "completed",
)

_ACTIVE = ("running", "queued", "result_ready", "reviewing")

_UNKNOWN = dict(state="interrupted", owner="unknown")


def _parse(tasks):
    """Return a list of phases or None if the snapshot is malformed."""
    if not isinstance(tasks, list):
        return None
    seen = set()
    phases = []
    for task in tasks:
        if not isinstance(task, dict):
            return None
        task_id = task.get("id")
        if not isinstance(task_id, str) or not task_id:
            return None
        if task_id in seen:
            return None
        seen.add(task_id)
        phase = task.get("phase")
        if not isinstance(phase, str) or phase not in PHASES:
            return None
        phases.append(phase)
    return phases


def _counts(phases):
    counts = dict.fromkeys(PHASES, 0)
    for phase in phases:
        counts[phase] += 1
    return counts


def resolve_next_action(tasks, *, available=True):
    if not available:
        return dict(_UNKNOWN, counts=dict.fromkeys(PHASES, 0))
    phases = _parse(tasks)
    if phases is None:
        return dict(_UNKNOWN, counts=dict.fromkeys(PHASES, 0))

    counts = _counts(phases)

    if counts["interrupted"]:
        state, owner = "interrupted", "unknown"
    elif counts["waiting_user"]:
        state, owner = "waiting_user", "user"
    elif any(counts[p] for p in _ACTIVE):
        state, owner = "working", "body"
    elif counts["completed"]:
        state, owner = "completed", "none"
    else:
        state, owner = "ready", "none"

    return dict(state=state, owner=owner, counts=counts)
