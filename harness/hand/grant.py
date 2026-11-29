"""SPEC_hand.md H1 — the grant: plan validation, recommendation, lifecycle.

Pure Python, stdlib only, no I/O. See docs/SPEC_hand.md sections 1 and 3.
"""
import itertools

TIERS = (120, 300, 600, 900, 1800)
MAX_SECONDS = 1800

_ids = itertools.count(1)


class PlanRefusal(Exception):
    """A plan (or a grant operation) the hand must refuse."""


def validate(plan):
    """Return the plan if it is well-formed, else raise PlanRefusal."""
    if not isinstance(plan, dict):
        raise PlanRefusal("plan must be a mapping")
    summary = plan.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise PlanRefusal("plan needs a summary")
    apps = plan.get("apps")
    if not isinstance(apps, list) or not apps:
        raise PlanRefusal("plan needs at least one app")
    steps = plan.get("steps")
    if not isinstance(steps, list) or not steps:
        raise PlanRefusal("plan needs at least one step")
    return plan


def recommend(plan):
    """Seconds: 60 + 20 x steps, rounded up to the next tier, capped at 1800."""
    validate(plan)
    raw = 60 + 20 * len(plan["steps"])
    for tier in TIERS:
        if raw <= tier:
            return tier
    return MAX_SECONDS


def longer(seconds):
    """The next tier above `seconds`, capped at 1800."""
    for tier in TIERS:
        if tier > seconds:
            return tier
    return MAX_SECONDS


def new_grant(plan, seconds, now):
    """Build a live grant. Refuses a duration above 1800 seconds."""
    validate(plan)
    if seconds > MAX_SECONDS:
        raise PlanRefusal("a grant never exceeds thirty minutes")
    seconds = longer(seconds)
    return {
        "id": "grant-%d" % next(_ids),
        "apps": list(plan["apps"]),
        "steps": list(plan["steps"]),
        "commission": bool(plan.get("commission")),
        "values": dict(plan.get("values") or {}),
        "irreversible_ok": list(plan.get("irreversible_ok") or []),
        "started_at": now,
        "expires_at": now + seconds,
        "stopped": False,
    }


def is_live(g, now):
    """True while the grant is neither stopped nor expired."""
    if not g or g.get("stopped"):
        return False
    return now < g["expires_at"]


def stop(g):
    """End the grant at once."""
    g["stopped"] = True
    return g


def extend(g, seconds, approved, now):
    """Extend only with a fresh approval; new expiry = now + seconds, capped."""
    if not approved:
        raise PlanRefusal("an expired grant is extended only by a new approval")
    seconds = min(seconds, MAX_SECONDS)
    g["expires_at"] = now + seconds
    return g
