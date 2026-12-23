"""THE ASKING — in-chat red-tier approval for the windowed body.

Context
-------
`harness/local_approval.py` asks the human at a TTY — the right surface for a
console run. But the packaged windowed app HAS no TTY: its console gate
auto-denied every red-tier command into a log nobody reads ("the gate was
present, careful, and speaking into a void" — palace drawer
gate-calibration-code-verified, 2026-07-31). The unified principle: an
approval gate is only correct relative to WHERE the human actually is.

This module is the chat-UI surface. When a turn carries a live `progress`
pipe (the SSE stream the chat page is already watching), a red-tier command
emits an `approval_request` event; the page renders an approval card with
Allow / Deny; the click POSTs to `/api/approval/<id>`, which resolves the
waiting future here.

Design
------
- Fail-closed: timeout (APPROVAL_TIMEOUT_MINUTES, default 10), stream error,
  or any answer that is not an explicit allow → DENY. A signed binary must
  never execute a destructive command because nobody said no.
- The wait is sliced into short intervals, each emitting an `approval_tick`
  keepalive, so the SSE idle-watchdog (which measures deadness, not duration)
  never mistakes a patient gate for an abandoned turn.
- Thread-safe resolution: the Flask thread calls `resolve()`, which lands the
  verdict on the agent's event loop via call_soon_threadsafe.
- Pure asyncio + stdlib; unit-testable without a UI.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import os
import re
import time
import uuid

log = logging.getLogger("aedelgard.body")

DEFAULT_TIMEOUT_MINUTES = 30.0
_TICK_SECONDS = 45.0

# approval_id -> {"fut": Future, "loop": loop, "command": str, "tier": str,
#                 "ts": float, "seen": bool, "delivered": dict[str, str]}
_pending: dict[str, dict] = {}

# approval_id -> (outcome, time.time(), surface) — recently settled gates, so
# every surface (Edge, Discord, the chat page) can read the same truth, and so
# a settled card can say WHICH device answered it.
_closed: dict[str, tuple] = {}
CLOSED_RETAIN_S = 600.0

# The gate's own vocabulary → the outcome every surface reads.
_OUTCOME_MAP = {
    "allowed": "approved",
    "denied": "denied",
    "timed_out": "timed_out",
    "failed": "withdrawn",
}


# The origin vocabulary: a turn's ``channel_id`` → the one line a card shows so
# the human is never ambushed by a contextless red-tier card. A background
# routine (steward, heartbeat, morning …) and a chat surface both name
# themselves here; anything else is passed through untouched.
_ORIGIN_LABELS = {
    "steward": "steward (scheduled housekeeping)",
    "heartbeat": "heartbeat (scheduled check)",
    "morning": "morning (scheduled briefing)",
    "goodnight": "goodnight (scheduled wrap-up)",
    "reflection": "reflection (scheduled)",
    "wake": "wake (one-shot wake)",
    "drone": "drone (worker review)",
    "dead_drop": "dead drop (kin letter)",
    "github": "github (pull request activity)",
    "azure": "azure (Azure DevOps activity)",
    "tower": "tower (chat)",
    "default": "chat",
}

# A Discord channel id is a snowflake: 15+ digits, and nothing else.
_SNOWFLAKE_RE = re.compile(r"^\d{15,}$")
# An already-formatted label ("steward (scheduled housekeeping)") — kept as-is
# so format_origin is idempotent and a human-written label is never re-mapped.
_ORIGIN_FORMATTED_RE = re.compile(r"^[^\s(]+\s+\(.*\)$")


def format_origin(channel_id) -> str:
    """Map a turn's ``channel_id`` to the origin line an approval card carries.

    ``"steward"`` → ``"steward (scheduled housekeeping)"``; a Discord snowflake
    → ``"discord (chat)"``; ``"ext:voice"`` → ``"extension:voice"``; empty (or
    whitespace, or ``None``) → ``""`` — a card with no origin says nothing
    rather than something vague. Already-formatted labels pass through
    unchanged, so calling this twice is harmless.
    """
    if channel_id is None:
        return ""
    try:
        value = str(channel_id).strip()
    except Exception:
        return ""
    if not value:
        return ""
    if _ORIGIN_FORMATTED_RE.match(value):
        return value                      # idempotent on a formatted label
    label = _ORIGIN_LABELS.get(value.lower()) or _ORIGIN_LABELS.get(value)
    if label:
        return label
    if value.startswith("ext:"):
        ext = value[len("ext:"):].strip()
        return f"extension:{ext}" if ext else ""
    if _SNOWFLAKE_RE.match(value):
        return "discord (chat)"
    return value


def _accepts_source(fn) -> bool:
    """True when ``fn`` can be handed a ``source=`` keyword.

    Legacy channels speak ``ask_approval_outcome(command, tier)`` only — the
    origin must never turn a working card into a TypeError, so we ask the
    signature first instead of assuming.
    """
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    for param in sig.parameters.values():
        if param.name == "source":
            return True
        if param.kind is inspect.Parameter.VAR_KEYWORD:
            return True
    return False


def _record_closed(approval_id: str, outcome: str,
                   surface: str | None = None) -> None:
    """Remember a settled gate: its outcome, and the surface that settled it."""
    _closed[approval_id] = (_OUTCOME_MAP.get(outcome, outcome), time.time(),
                            surface)


def timeout_minutes() -> float:
    """Approval wait bound, minutes. Fail-closed deny when it elapses."""
    try:
        v = float(os.environ.get("APPROVAL_TIMEOUT_MINUTES", "") or
                  DEFAULT_TIMEOUT_MINUTES)
        return v if v > 0 else DEFAULT_TIMEOUT_MINUTES
    except ValueError:
        return DEFAULT_TIMEOUT_MINUTES


async def _ask_one_channel(channel, command: str, tier: str, source: str | None = None):
    """Ask ONE channel; return ``(surface_name, raw_outcome)``.

    Prefers the A1.4 outcome protocol (``ask_approval_outcome``); a channel
    speaking only the boolean protocol answers ``allowed``/``denied``. Never
    interprets the raw outcome here — ``ask_everywhere`` decides what settles.

    ``source`` is the card's origin line (see :func:`format_origin`). It is
    handed to a channel ONLY when that channel's ``ask_approval_outcome`` can
    take it — a legacy channel speaking ``(command, tier)`` is asked exactly as
    before, so stamping an origin never turns a working card into a TypeError.
    """
    name = getattr(channel, "name", None) or "channel"
    ask_outcome = getattr(channel, "ask_approval_outcome", None)
    if callable(ask_outcome):
        if source and _accepts_source(ask_outcome):
            try:
                return name, await ask_outcome(command, tier, source=source)
            except TypeError:
                # The signature lied (C callable, decorator, …): ask as before
                # rather than lose the card over an origin label.
                log.debug("ask_approval_outcome rejected source=; retrying bare",
                          exc_info=True)
        return name, await ask_outcome(command, tier)
    ask = getattr(channel, "ask_approval", None)
    if callable(ask):
        return name, ("allowed" if await ask(command, tier) else "denied")
    return name, "cannot_ask"


async def _ask_tracked(channel, command: str, tier: str, delivered: dict,
                       source: str | None = None):
    """``_ask_one_channel`` that also keeps the per-surface delivery ledger.

    The ledger says ``"sent"`` the moment the ask is dispatched (the card is
    ON its way even while nobody has answered), then honestly downgrades to
    ``"cannot_ask"`` when the channel cannot ask at all and ``"failed"`` when
    the ask raises. Losing the race keeps ``"sent"``: the card did reach it.

    ``source`` rides the card through to the channel (see
    :func:`_ask_one_channel`); leaving it ``None`` changes nothing.
    """
    name = getattr(channel, "name", None) or "channel"
    delivered[name] = "sent"
    try:
        name, res = await _ask_one_channel(channel, command, tier, source=source)
    except asyncio.CancelledError:
        raise
    except Exception:
        delivered[name] = "failed"
        raise
    delivered[name] = "cannot_ask" if res == "cannot_ask" else "sent"
    return name, res


async def _emit_approval_request(emit, approval_id: str, command: str,
                                 tier: str, card, gate_minutes: float,
                                 delivered: dict) -> None:
    """Announce the gate on ``emit`` as an ``approval_request`` card.

    The card carries the tier, the wait bound and the classifier's reason
    (:func:`harness.safety.card_reason`, blank when it cannot speak), plus every
    extra field of a consent ``card`` except its own ``command`` — the gate's
    ``command`` is the one surfaces render.

    The delivery ledger is honest here: ``"failed"`` the moment the emit raises
    (and the exception is re-raised so the gate fails closed), ``"sent"`` once
    the card is on its way.
    """
    try:
        from .safety import card_reason
        _reason = card_reason(command, tier)
    except Exception:
        _reason = ""
    _ev = dict(type="approval_request", approval_id=approval_id,
               command=command, tier=tier,
               reason=_reason,
               timeout_minutes=gate_minutes)
    if card:
        _ev.update({k: v for k, v in card.items() if k != "command"})
    try:
        await emit(**_ev)
    except Exception:
        delivered["tower"] = "failed"
        raise
    delivered["tower"] = "sent"


async def _emit_approval_resolved(emit, approval_id: str, outcome: str,
                                  surface: str | None) -> None:
    """Tell the pipe the gate has settled; a dead pipe never fails the gate."""
    if emit is None:
        return
    try:
        await emit(type="approval_resolved", approval_id=approval_id,
                   allowed=(outcome == "allowed"),
                   timed_out=(outcome == "timed_out"),
                   surface=surface)
    except Exception:
        pass


async def _settle_and_cancel_waiters(channels, waiters: set,
                                     surface: str | None) -> None:
    """Tear the gate down: name the winner, then cancel every losing waiter.

    A channel whose card is about to be cancelled because ANOTHER device
    answered learns which surface won, so its extension can render
    "answered on edge" instead of a bare "answered elsewhere". A ``timeout``
    (or an unnamed surface) is nobody's win and is not propagated.
    """
    if surface and surface != "timeout":
        for channel in channels:
            setter = getattr(channel, "set_settled_surface", None)
            try:
                if callable(setter):
                    setter(surface)
                elif hasattr(channel, "_settled_surface"):
                    channel._settled_surface = surface
            except Exception:
                pass
    for t in list(waiters):
        if not t.done():
            t.cancel()
    if waiters:
        try:
            await asyncio.gather(*waiters, return_exceptions=True)
        except asyncio.CancelledError:
            pass
        except Exception:
            pass


async def ask_everywhere(command: str, tier: str, emit=None, hub=None, card=None,
                         *, timeout_seconds: float | None = None) -> str:
    """ONE ASKING (SPEC_convoy5 A1.1): one gate, every surface.

    Registers the gate in the pending registry exactly as
    ``request_approval_outcome`` did — so the Tower and the Edge widget (which
    read ``pending()``) always see it — and emits the card events to ``emit``
    when one is given (``emit=None`` means no pipe: nothing is emitted).

    When ``hub`` is given, every channel from ``hub.asking_channels()`` (A1.3)
    is asked concurrently. The gate returns on the FIRST real answer from any
    surface — a channel's ``allowed``/``denied``, a ``resolve(surface=...)``
    from the Tower or Edge — or at its own ``timeout_minutes()`` deadline.
    ``cannot_ask``, ``timed_out``, any other outcome or an exception simply
    drops that surface out; it never denies for everyone.

    Every gate also carries a per-surface delivery ledger (``delivered``,
    SPEC_omnichannel_approvals §2): the Tower and the Edge start
    ``"registered"``, a channel becomes ``"sent"`` when it is asked (or
    ``"cannot_ask"`` / ``"failed"``), and ``mark_seen(id, surface)`` records
    ``"seen"``. The settled surface is kept for ``closed()``.

    ``card["source"]`` — a formatted origin line, see :func:`format_origin` —
    rides the gate too: it is carried on the emitted ``approval_request``,
    listed by :func:`pending` and handed to every channel whose
    ``ask_approval_outcome`` can accept it, so a card opened by a background
    routine says so on every surface.

    ``timeout_seconds`` is an explicit per-gate bound that OVERRIDES the
    ``APPROVAL_TIMEOUT_MINUTES`` env bound when it is a positive number; left at
    ``None`` (the default) the gate waits exactly as long as it always did.

    Returns exactly one of 'allowed', 'denied', 'timed_out' or 'failed' (or
    'cancelled' in ``_closed`` when the asking task was cancelled); never
    raises on plumbing failure (an emit that raises on ``approval_request``
    gives 'failed'). A ``CancelledError`` is a CALLER cancellation, not a
    failure: the pending future is cancelled, the gate leaves ``_pending``,
    ``_closed`` records 'cancelled', and the ``CancelledError`` is re-raised so
    the turn really stops.
    """
    approval_id = uuid.uuid4().hex
    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()
    # An explicit per-gate bound wins over the env setting, so a caller that
    # must answer inside its own deadline (a watchdog-capped turn) can say so.
    override: float | None = None
    if timeout_seconds is not None:
        try:
            override = float(timeout_seconds)
        except (TypeError, ValueError):
            override = None
    if override is not None and override > 0:
        bound = override
        gate_minutes = bound / 60.0
    else:
        gate_minutes = timeout_minutes()
        bound = gate_minutes * 60.0
    deadline = time.monotonic() + bound
    rec = {
        "fut": fut, "loop": loop, "command": command,
        "tier": tier, "ts": time.time(), "seen": False,
        "deadline": deadline, "timeout_minutes": gate_minutes,
        "surface": None,
    }
    if card:                       # a consent card rides the same gate
        rec.update(card)
    # The origin line a card carries (which routine or turn opened this gate).
    # Absent/empty means "no origin" — every existing surface renders the same
    # card it always did.
    source = rec.get("source") or ""
    # The per-surface delivery ledger. Tower and Edge read the gate straight
    # out of ``pending()``, so from birth they are "registered"; a channel is
    # added the moment it is asked. ``delivered`` is the live dict on the
    # registry record, so a reader of ``pending()`` sees updates immediately.
    rec["delivered"] = {"edge": "registered", "tower": "registered"}
    delivered = rec["delivered"]
    _pending[approval_id] = rec
    outcome = "answered_elsewhere"
    surface = None
    channels: list = []
    # A shield around the tower/edge verdict: cancelling it on settle never
    # touches the shared future a late resolve() may still be holding.
    resolver = asyncio.shield(fut)
    waiters: set = {resolver}
    try:
        if emit is not None:
            await _emit_approval_request(emit, approval_id, command, tier,
                                         card, gate_minutes, delivered)
        if hub is not None:
            try:
                channels = list(hub.asking_channels())
            except Exception as e:
                log.warning(f"Approval hub lookup failed: {e}")
                channels = []
            for channel in channels:
                waiters.add(asyncio.ensure_future(
                    _ask_tracked(channel, command, tier, delivered,
                                 source=source or None)))
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                outcome, surface = "timed_out", "timeout"
                break
            done, still = await asyncio.wait(
                waiters, timeout=min(_TICK_SECONDS, remaining),
                return_when=asyncio.FIRST_COMPLETED)
            waiters = set(still)
            if not done:
                # Keepalive: the gate is patient, not dead. Keeps the SSE
                # idle-watchdog and the human's card honest about the wait.
                if emit is not None:
                    try:
                        await emit(type="approval_tick",
                                   approval_id=approval_id,
                                   remaining_seconds=int(max(
                                       0, deadline - time.monotonic())))
                    except Exception:
                        pass
                continue
            settled = False
            for t in done:
                if t is resolver:
                    if fut.done() and not fut.cancelled():
                        try:
                            allowed = bool(fut.result())
                        except Exception:
                            allowed = False
                        rec = _pending.get(approval_id) or {}
                        surface = rec.get("surface") or "tower"
                        outcome = "allowed" if allowed else "denied"
                        settled = True
                        break
                    continue
                try:
                    name, res = t.result()
                except asyncio.CancelledError:
                    continue
                except Exception:
                    continue
                if res in ("allowed", "denied"):
                    outcome, surface = res, name
                    settled = True
                    break
            if settled:
                break
            if not waiters:  # nothing left to wait on (defensive)
                outcome = "failed"
                break
        await _emit_approval_resolved(emit, approval_id, outcome, surface)
        log.info(f"🔴 Approval {approval_id[:8]} {outcome} via "
                 f"{surface or 'unknown'}: {command[:120]}")
        return outcome
    except asyncio.CancelledError:
        # The CALLER was cancelled (the turn was abandoned / the watchdog fired
        # / the app closed): not a failure and not a decision. Tear the gate
        # down honestly — cancel the pending future, say so in the log, and let
        # the ``finally`` below record 'cancelled' in ``_closed`` and remove the
        # gate from ``_pending`` — then re-raise so the cancellation really
        # stops the turn instead of being swallowed into a 'failed' deny.
        outcome = "cancelled"
        log.info(f"🔴 Approval {approval_id[:8]} cancelled via "
                 f"{surface or 'unknown'}: {command[:120]}")
        if not fut.done():
            try:
                fut.cancel()
            except Exception:  # a loop already gone; the finally still runs
                pass
        raise
    except Exception as e:  # any plumbing failure → deny, never crash the turn
        log.warning(f"UI approval failed ({e}) — DENIED (fail-closed): "
                    f"{command}")
        log.info(f"🔴 Approval {approval_id[:8]} failed via "
                 f"{surface or 'unknown'}: {command[:120]}")
        outcome = "failed"
        return "failed"
    finally:
        # A channel whose card is about to be cancelled because ANOTHER device
        # answered learns which surface won, so its extension can render
        # "answered on edge" instead of a bare "answered elsewhere".
        await _settle_and_cancel_waiters(channels, waiters, surface)
        _record_closed(approval_id, outcome, surface=surface)
        _pending.pop(approval_id, None)


async def ask_consent(title: str, body: str, size_bytes: int,
                      emit=None, hub=None, command: str | None = None) -> str:
    """Ask the human to allow ONE download, with the reason in their own words.

    Same gate, same registry, same fail-closed rules as :func:`ask_everywhere`
    — one asking, every surface — but the card it registers and emits is a
    CONSENT card: ``kind="consent"`` with the ``title``, the ``body`` and the
    exact ``size_bytes``, and a single-line ``command`` for the surfaces that
    render plain text. Returns 'allowed', 'denied', 'timed_out' or 'failed';
    anything but 'allowed' means the caller must fetch nothing.
    """
    # ``command`` is the ONE-LINE text the surfaces that can only show text
    # (Discord, the console) put in front of the human — SPEC_drone_kit.md §5
    # names it "a one-line text for surfaces that can only show text". The
    # card builder computes the full sentence ("Download the drone kit
    # (≈N MB)? Without Playwright the drone cannot see. …"); it was silently
    # DROPPED from 2026-11-06 to 2026-11-08, leaving Discord with the bare
    # title and no reason. Fall back to the title so a caller that passes no
    # command still asks a coherent question.
    return await ask_everywhere(command or title, "consent", emit=emit, hub=hub,
                                card={"kind": "consent", "title": title,
                                      "body": body, "size_bytes": size_bytes})


async def request_approval_outcome(command: str, tier: str, emit) -> str:
    """The no-hub form of :func:`ask_everywhere` (kept for every caller)."""
    return await ask_everywhere(command, tier, emit, None)


async def request_approval(command: str, tier: str, emit) -> bool:
    """Fail-closed boolean wrapper: True only on an explicit allow."""
    return (await request_approval_outcome(command, tier, emit)) == "allowed"


def resolve(approval_id: str, allow: bool, surface: str = "tower") -> bool:
    """Land a verdict from any thread. Returns False if unknown/expired.

    ``surface`` names where the answer came from ('tower', 'edge'); it is
    recorded on the gate so the settle log line can say where it was decided,
    ``closed()`` can report the winning surface, and the losing surfaces can
    be told who won.
    """
    rec = _pending.get(approval_id)
    if not rec:
        return False
    rec["surface"] = surface
    fut, loop = rec["fut"], rec["loop"]

    def _set() -> None:
        if not fut.done():
            fut.set_result(bool(allow))

    try:
        loop.call_soon_threadsafe(_set)
    except RuntimeError:  # loop already closed — the turn is gone
        return False
    return True


def mark_seen(approval_id: str, surface: str | None = None) -> bool:
    """Mark a waiting gate as shown. False if unknown/expired.

    ``surface`` is optional so every existing caller keeps working; when it is
    given ('edge', 'tower', a channel name) the delivery ledger records that
    this surface has actually put the card in front of the human.
    """
    rec = _pending.get(approval_id)
    if not rec:
        return False
    rec["seen"] = True
    if surface:
        delivered = rec.get("delivered")
        if not isinstance(delivered, dict):
            delivered = {}
            rec["delivered"] = delivered
        delivered[surface] = "seen"
    return True


def closed() -> list:
    """Recently settled gates: [{"id", "outcome", "surface"}], pruned at 10 min.

    ``surface`` names the device that answered ('tower', 'edge', 'discord',
    'timeout'), so a settled card can say where it was decided; it is None
    when the gate never named a winner (a plumbing failure).
    """
    now = time.time()
    for approval_id in [k for k, entry in _closed.items()
                        if now - entry[1] >= CLOSED_RETAIN_S]:
        _closed.pop(approval_id, None)
    rows = []
    for approval_id, entry in _closed.items():
        outcome = entry[0]
        surface = entry[2] if len(entry) > 2 else None
        rows.append({"id": approval_id, "outcome": outcome,
                     "surface": surface})
    return rows


def pending_count() -> int:
    """Observability hook: how many approvals are currently waiting."""
    return len(_pending)


def pending() -> list:
    """JSON-safe snapshot of every waiting gate (no future, no loop)."""
    now = time.monotonic()
    rows = []
    for approval_id, rec in _pending.items():
        row = {
            "approval_id": approval_id,
            "command": rec.get("command", ""),
            "tier": rec.get("tier", ""),
            "remaining_seconds": int(max(0, rec.get("deadline", now) - now)),
            "timeout_minutes": rec.get("timeout_minutes",
                                       DEFAULT_TIMEOUT_MINUTES),
            "delivered": dict(rec.get("delivered") or {}),
        }
        # A CONSENT gate (the drone kit) carries its own card: the title, the
        # body the human reads, and the exact payload size. The chat page and
        # the Edge widget branch on ``kind`` to render a consent card instead
        # of a command card; an ordinary gate's row is unchanged.
        if rec.get("kind") == "consent":
            row["kind"] = "consent"
            row["title"] = rec.get("title", "")
            row["body"] = rec.get("body", "")
            row["size_bytes"] = int(rec.get("size_bytes") or 0)
        if rec.get("reason"):
            row["reason"] = rec["reason"]
        # WHICH turn or routine opened this gate. Rendered as an "Origin:" line
        # by every card surface; omitted entirely when there is none, so an
        # ordinary card's row is unchanged.
        if rec.get("source"):
            row["source"] = rec["source"]
        # WHICH RECIPE (SPEC_sanctified_recipes.md §3): a red gate opened for a
        # local command carries its name and the exact SHA-256 the card was
        # built from, so the page can offer "allow & sanctify" and the Tower can
        # re-check that the recipe has not changed since (TOCTOU guard).
        if rec.get("recipe_name"):
            row["recipe_name"] = rec["recipe_name"]
        if rec.get("recipe_sha256"):
            row["recipe_sha256"] = rec["recipe_sha256"]
        rows.append(row)
    return rows


def get_pending(approval_id: str) -> dict | None:
    """One waiting gate as a shallow JSON-safe copy (no future, no loop).

    ``None`` when the gate is unknown, already settled, or expired — the same
    fail-closed answer ``resolve()`` gives.
    """
    rec = _pending.get(approval_id)
    if not rec:
        return None
    return {k: v for k, v in rec.items() if k not in ("fut", "loop")}
