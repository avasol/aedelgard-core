"""Steward & Dreamer — the scheduler's two silent rhythms, extracted.

`harness/scheduler.py` conducts; this module holds the two silent rhythms it
conducts, so neither the schedules, the prompts nor the loop bodies crowd the
Scheduler class:

  1. Steward (`STEWARD_TIMES`, workday slots, silent): bounded HOUSEKEEPING —
     verify seals, ledger parity, file what is out of order. Palace only, no
     Discord output, and it never touches the ambient dream threads.
  2. Dreamer / ambient reflection (`REFLECTION_TIMES`, workday slots, silent):
     OFF-DUTY thinking — palace only, no chores. It owns the dream threads.

The two schedules are DELIBERATELY disjoint: the Steward tends the body's
ledgers while the Dreamer is off duty, so the two never crowd one turn.

They are separate rhythms with separate persisted toggles: AEDELGARD_STEWARD /
AEDELGARD_REFLECTION seed the defaults on first boot; afterwards
config/scheduler_state.json is the truth, and `apply_rhythms()` flips either
one live.

THE SWITCH (2026-12-16): both rhythms are OFF, and out of sight, unless
AEDELGARD_STEWARD_DREAMER=1. Off means no loop starts, no tick runs, no model
is called, and the Tower shows neither of them. The code, the persisted
toggles and models, ambient_state.json and the palace are left exactly as they
are, so turning the switch back on restores them as they were.

Nothing here imports `harness.scheduler` at module-import time — the Scheduler
object is passed in as `scheduler`, so the two modules never form a cycle.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time as _time
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

# Shared with harness/scheduler.py on purpose: a Steward or Dreamer tick is a
# scheduler tick, and the body's log keeps naming it `[aedelgard.scheduler]`.
log = logging.getLogger("aedelgard.scheduler")

try:
    CET = ZoneInfo("Europe/Stockholm")
except Exception:
    # Windows/minimal builds may lack the IANA tz db (no `tzdata`).
    # Degrade to UTC rather than crash the whole launch; schedule times
    # are still honoured, just anchored to UTC.
    log.warning("Europe/Stockholm tz unavailable; falling back to UTC")
    CET = timezone.utc

# Steward slots (workdays only, silent — bounded operational housekeeping).
# DELIBERATELY DISJOINT from REFLECTION_TIMES: the Steward tends the body's
# ledgers while the Dreamer is off duty, so the two never crowd one turn.
STEWARD_TIMES = (time(10, 0), time(16, 0))
# Dreamer / ambient reflection slots (workdays only, silent — palace-only
# side effects). Off-duty thinking: no chores, no housekeeping.
REFLECTION_TIMES = (time(11, 0), time(14, 0), time(17, 0), time(20, 0))
REFLECTION_BOOT_GRACE_SEC = 90

# A slot fires only inside this grace after its minute; past it, the tick is
# simply missed rather than replayed hours late.
SLOT_GRACE_SEC = 600

# The two silent rhythms carry their own toggles. Env seeds the DEFAULT on a
# body whose scheduler_state.json does not yet name them; after that the state
# file is the truth (so a Tower toggle is never resurrected by the env).
STEWARD_ENV = "AEDELGARD_STEWARD"
DREAMER_ENV = "AEDELGARD_REFLECTION"
FALSY = ("0", "false", "off", "no")
SWITCH_ENV = "AEDELGARD_STEWARD_DREAMER"


def env_flag(name: str, default: bool = True) -> bool:
    """Read a boolean env toggle; absent/garbled values fall back to `default`."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in FALSY


def switched_on() -> bool:
    """The one switch over both rhythms (SWITCH_ENV). OFF unless set truthy."""
    return env_flag(SWITCH_ENV, False)


# The Dreamer's own tool: not advertised, and refused if called, while switched off.
SWITCHED_TOOLS = frozenset({"thread_close"})
OFF_NOTE = "Steward & Dreamer are switched off on this body; there is no dream thread to set down."


def hide_switched_tools(defs) -> list:
    """`defs` as a new list, without the Dreamer's tool while switched off."""
    return list(defs) if switched_on() else [t for t in defs if t.get("name") not in SWITCHED_TOOLS]


def coerce_flag(value, fallback: bool) -> bool:
    """A persisted toggle must be a real bool; anything else keeps `fallback`."""
    return value if isinstance(value, bool) else fallback


def times_label(times, note: str) -> str:
    """Human label for a set of CET slots, e.g. '10:00/16:00 CET (workdays, ...)'."""
    return "/".join(f"{t.hour:02d}:{t.minute:02d}" for t in times) + f" CET ({note})"


def next_slot_at(times, now: datetime | None = None, workday_only: bool = True):
    """The next workday slot from `times` strictly after `now`, as CET datetime.

    Scans up to 10 days ahead so a Friday evening still names Monday's slot.
    Returns None on an empty schedule / unusable clock — never raises.
    """
    try:
        if not times:
            return None
        ref = now or datetime.now(CET)
        probe = ref
        for _ in range(10):
            if not (workday_only and probe.weekday() >= 5):
                for slot in sorted(times):
                    cand = probe.replace(hour=slot.hour, minute=slot.minute,
                                         second=0, microsecond=0)
                    if cand > ref:
                        return cand
            probe = (probe + timedelta(days=1)).replace(
                hour=0, minute=0, second=0, microsecond=0)
    except Exception:
        return None
    return None


def rhythm_status(scheduler, now_cet: datetime) -> dict:
    """The Steward/Dreamer slice of `Scheduler.get_status()`.

    Two rhythms with two toggles and two disjoint schedules. A rhythm that is
    switched OFF reports no next slot (nothing will fire). With the master
    switch off, the two rhythms are not reported at all.
    """
    if not switched_on():
        return {"steward_dreamer": False}
    steward_on = bool(getattr(scheduler, "steward_enabled", True))
    dreamer_on = bool(getattr(scheduler, "dreamer_enabled", True))
    steward_next = next_slot_at(STEWARD_TIMES, now_cet) if steward_on else None
    dreamer_next = next_slot_at(REFLECTION_TIMES, now_cet) if dreamer_on else None
    return {
        "steward_enabled": steward_on,
        "dreamer_enabled": dreamer_on,
        "steward_times": times_label(STEWARD_TIMES, "workdays, silent — housekeeping"),
        "dreamer_times": times_label(REFLECTION_TIMES, "workdays, silent — quiet threads"),
        "steward_next_at": steward_next.isoformat() if steward_next else None,
        "dreamer_next_at": dreamer_next.isoformat() if dreamer_next else None,
        "steward_model": getattr(scheduler, "steward_model", None),
        "dreamer_model": getattr(scheduler, "dreamer_model", None),
        "heartbeat_model": getattr(scheduler, "heartbeat_model", None),
        # Kept for older Tower panes / scripts that still read the old key.
        "reflection_times": "11:00/14:00/17:00/20:00 CET (workdays, silent — palace only)",
    }


KEEP = object()  # "leave this rhythm's model as it is" (None means: the brain's own)


def coerce_model(value) -> str | None:
    """A persisted model choice is a non-empty string; anything else is 'the brain's own'."""
    return value.strip() if isinstance(value, str) and value.strip() else None


def publish_models(scheduler):
    """Hand the chosen models to the agent, keyed by each rhythm's channel.

    The turn router (harness/tier_routing.rhythm_model) reads them from there.
    """
    chosen = {"steward": getattr(scheduler, "steward_model", None),
              "reflection": getattr(scheduler, "dreamer_model", None),
              "heartbeat": getattr(scheduler, "heartbeat_model", None)}
    try:
        scheduler.agent.rhythm_models = {k: v for k, v in chosen.items() if v}
    except Exception as e:
        log.warning(f"Could not publish rhythm models to the agent: {e}")


def apply_rhythms(scheduler, steward_enabled: bool | None = None,
                  dreamer_enabled: bool | None = None,
                  steward_model=KEEP, dreamer_model=KEEP,
                  heartbeat_model=KEEP):
    """Flip the Steward and/or Dreamer toggle and persist it (thread-safe).

    `steward_model` / `dreamer_model` / `heartbeat_model` choose the model a
    rhythm's ticks run on: a model id, or None for the brain's own. Omitted, the
    choice is untouched.

    Either argument may be omitted (None = leave that rhythm as it is). A
    rhythm switched ON starts its loop if it is not already running; a rhythm
    switched OFF is NOT cancelled mid-tick — the loop notices the flag on its
    next iteration, so an in-flight housekeeping turn is never guillotined
    (same discipline as set_heartbeat).

    With the master switch off nothing changes: the persisted choices wait.
    """
    if not switched_on():
        log.info("Rhythms not set: Steward & Dreamer are switched off.")
        return
    if steward_enabled is not None:
        scheduler.steward_enabled = bool(steward_enabled)
    if dreamer_enabled is not None:
        scheduler.dreamer_enabled = bool(dreamer_enabled)
    if steward_model is not KEEP:
        scheduler.steward_model = coerce_model(steward_model)
    if dreamer_model is not KEEP:
        scheduler.dreamer_model = coerce_model(dreamer_model)
    if heartbeat_model is not KEEP:
        scheduler.heartbeat_model = coerce_model(heartbeat_model)
    publish_models(scheduler)
    scheduler._save_state()
    log.info(f"Rhythms set: steward={scheduler.steward_enabled}, "
             f"dreamer={scheduler.dreamer_enabled}")
    ensure_rhythm_loops(scheduler)


def init_rhythms(scheduler):
    """Fresh per-boot rhythm state: env-seeded toggles + empty fired-slot sets.

    The env vars only supply the FIRST default: once scheduler_state.json names
    a toggle, the file wins (so a Tower choice survives a restart).
    """
    scheduler.steward_enabled = env_flag(STEWARD_ENV, True)
    scheduler.dreamer_enabled = env_flag(DREAMER_ENV, True)
    # The brain's own model until the state file or the Tower says otherwise.
    scheduler.steward_model = scheduler.dreamer_model = scheduler.heartbeat_model = None
    # Each (date, slot) key fires once per day; the two rhythms keep separate sets.
    scheduler._fired_reflections = set()
    scheduler._fired_stewards = set()


def coerce_fired(value) -> set[str]:
    """Persisted fired-slot keys as a set[str]; anything malformed yields set().

    A key is a non-empty string (`YYYY-MM-DD:HHMM`); blank/non-string items are
    dropped, as are non-list containers (None, dicts, scalars, bare strings).
    Never raises: an older or hand-edited state file must not stop the boot.
    """
    if value is None or isinstance(value, (str, bytes, bytearray, dict)):
        return set()
    try:
        items = list(value)
    except Exception:
        return set()
    keys: set[str] = set()
    for item in items:
        if isinstance(item, str):
            key = item.strip()
            if key:
                keys.add(key)
    return keys


def sorted_fired(value) -> list[str]:
    """The deterministic (sorted) persisted form of a fired-slot set."""
    return sorted(coerce_fired(value))


def load_rhythm_toggles(scheduler, data: dict):
    """Restore persisted toggles: a real bool wins, ABSENT/garbage keeps the default.

    The fired-slot sets come back too, so a restart inside a slot's grace window
    does not replay a Steward/Dreamer tick that already fired (see `slot_key`).
    """
    scheduler.steward_enabled = coerce_flag(
        data.get("steward_enabled"), getattr(scheduler, "steward_enabled", True))
    scheduler.dreamer_enabled = coerce_flag(
        data.get("dreamer_enabled"), getattr(scheduler, "dreamer_enabled", True))
    scheduler.steward_model = coerce_model(data.get("steward_model"))
    scheduler.dreamer_model = coerce_model(data.get("dreamer_model"))
    scheduler.heartbeat_model = coerce_model(data.get("heartbeat_model"))
    scheduler._fired_stewards = coerce_fired(data.get("fired_stewards"))
    scheduler._fired_reflections = coerce_fired(data.get("fired_reflections"))
    publish_models(scheduler)


def rhythm_toggles(scheduler) -> dict:
    """The persisted-toggle slice of scheduler_state.json (getattr-safe for __new__)."""
    return {
        "steward_enabled": bool(getattr(scheduler, "steward_enabled", True)),
        "dreamer_enabled": bool(getattr(scheduler, "dreamer_enabled", True)),
        "steward_model": getattr(scheduler, "steward_model", None),
        "dreamer_model": getattr(scheduler, "dreamer_model", None),
        "heartbeat_model": getattr(scheduler, "heartbeat_model", None),
        "fired_stewards": sorted_fired(getattr(scheduler, "_fired_stewards", ())),
        "fired_reflections": sorted_fired(getattr(scheduler, "_fired_reflections", ())),
    }


def save_rhythm_state(scheduler):
    """Persist the fired-slot claim BEFORE the routine awaits (restart-safe).

    Guarded with `callable(getattr(...))` so minimal test doubles without
    `_save_state` keep working, and never lets a disk hiccup kill a rhythm.
    """
    save = getattr(scheduler, "_save_state", None)
    if not callable(save):
        return
    try:
        save()
    except Exception as e:
        log.warning(f"Could not persist rhythm state: {e}")


def start_rhythm_loops(scheduler):
    """Spawn each ENABLED silent rhythm's loop (called once from Scheduler.start).

    Idempotent: a rhythm whose task is already alive is left alone, so a second
    start() — a restart seam, or a Tower toggle racing the boot — never spawns a
    second wake. The loops themselves re-read their toggle every iteration, so a
    rhythm switched ON later via `set_rhythms()` (or the Tower) starts without help.
    With the master switch off, neither loop is started.
    """
    if not switched_on():
        log.info(f"Steward & Dreamer switched off ({SWITCH_ENV} not set): no loops started.")
        return
    for attr, enabled, factory, label in (
        ("_steward_task", getattr(scheduler, "steward_enabled", True),
         scheduler._steward_loop, "Steward rhythm started (housekeeping, silent)."),
        ("_reflection_task", getattr(scheduler, "dreamer_enabled", True),
         scheduler._reflection_loop, "Dreamer rhythm started (off-duty reflection, silent)."),
    ):
        if not enabled:
            continue
        existing = getattr(scheduler, attr, None)
        is_done = getattr(existing, "done", None)
        if existing is not None and callable(is_done) and not is_done():
            continue  # already looping — never spawn a duplicate wake
        setattr(scheduler, attr, asyncio.ensure_future(factory()))
        log.info(label)


def ensure_rhythm_loops(scheduler):
    """Start any ENABLED silent rhythm whose loop is not yet running.

    Never cancels a disabled rhythm's in-flight turn: the loop itself re-reads
    its toggle each iteration and idles out. Safe to call from inside the event
    loop or from a Flask thread (via the captured loop).
    """
    if not switched_on():
        return
    try:
        current = asyncio.current_task()
        running = asyncio.get_running_loop()
    except RuntimeError:
        current = running = None
    for attr, enabled, factory in (
        ("_steward_task", getattr(scheduler, "steward_enabled", True),
         scheduler._steward_loop),
        ("_reflection_task", getattr(scheduler, "dreamer_enabled", True),
         scheduler._reflection_loop),
    ):
        if not enabled:
            continue
        existing = getattr(scheduler, attr, None)
        if existing is not None and not existing.done() and existing is not current:
            continue  # already looping
        try:
            if running is not None:
                setattr(scheduler, attr, running.create_task(factory()))
            elif scheduler._loop and scheduler._loop.is_running():
                setattr(scheduler, attr, asyncio.run_coroutine_threadsafe(
                    factory(), scheduler._loop))
            else:
                log.info(f"Rhythm {attr} enabled but no event loop available yet "
                         f"(start() will spawn it).")
        except Exception as e:
            log.warning(f"Could not start rhythm {attr}: {e}")


def slot_key(today_str: str, slot: time) -> str:
    """One key per (day, slot) so each slot fires exactly once per day."""
    return f"{today_str}:{slot.hour:02d}{slot.minute:02d}"


def trim_fired(fired: set, today_str: str) -> set:
    """Drop keys from earlier days so the fired-set cannot grow unbounded."""
    if len(fired) > 32:
        return {k for k in fired if k.startswith(today_str)}
    return fired


async def steward_loop(scheduler):
    """The STEWARD — silent, bounded housekeeping at STEWARD_TIMES (workdays).

    Operational only: verify seals, ledger parity, tidy what is out of order.
    It never touches the ambient dream threads (those belong to the Dreamer)
    and never speaks to Discord. A disabled steward idles here.
    """
    try:
        await asyncio.sleep(REFLECTION_BOOT_GRACE_SEC)
        while True:
            if not getattr(scheduler, "steward_enabled", True):
                await asyncio.sleep(300)
                continue

            now = datetime.now(CET)
            today_str = now.strftime("%Y-%m-%d")

            # Housekeeping runs on workdays, like every other rhythm.
            if now.weekday() >= 5:
                await asyncio.sleep(300)
                continue

            for slot in STEWARD_TIMES:
                key = slot_key(today_str, slot)
                if key in scheduler._fired_stewards:
                    continue
                target_dt = now.replace(
                    hour=slot.hour, minute=slot.minute,
                    second=0, microsecond=0,
                )
                # Fire if we're at/past the slot but within the grace.
                if (now >= target_dt
                        and (now - target_dt).total_seconds() < SLOT_GRACE_SEC):
                    scheduler._fired_stewards.add(key)
                    scheduler._fired_stewards = trim_fired(
                        scheduler._fired_stewards, today_str)
                    # Claim the slot on disk BEFORE the turn runs: a restart
                    # mid-turn (or within the grace) then reloads this key and
                    # does not fire the same slot a second time.
                    save_rhythm_state(scheduler)
                    log.info(f"Steward [{key}]: firing (silent housekeeping)")
                    await scheduler._steward_routine()

            scheduler._fired_stewards = trim_fired(
                scheduler._fired_stewards, today_str)

            await asyncio.sleep(60)
    except asyncio.CancelledError:
        log.info("Steward loop cancelled.")
    except Exception as e:
        log.exception(f"Steward loop error: {e}")


async def dreamer_loop(scheduler):
    """The DREAMER — silent palace-only reflection at a cadence.

    Off-duty thinking, not housekeeping: the Steward owns the chores (see
    STEWARD_TIMES). A disabled dreamer idles here until its toggle returns.
    """
    try:
        await asyncio.sleep(REFLECTION_BOOT_GRACE_SEC)
        while True:
            if not getattr(scheduler, "dreamer_enabled", True):
                await asyncio.sleep(300)
                continue

            now = datetime.now(CET)
            today_str = now.strftime("%Y-%m-%d")

            # Weekend: skip, but keep looping (cheap poll).
            if now.weekday() >= 5:
                await asyncio.sleep(300)
                continue

            for slot in REFLECTION_TIMES:
                key = slot_key(today_str, slot)
                if key in scheduler._fired_reflections:
                    continue
                target_dt = now.replace(
                    hour=slot.hour, minute=slot.minute,
                    second=0, microsecond=0,
                )
                # Fire if we're at/past the slot but within the grace.
                if (now >= target_dt
                        and (now - target_dt).total_seconds() < SLOT_GRACE_SEC):
                    scheduler._fired_reflections.add(key)
                    scheduler._fired_reflections = trim_fired(
                        scheduler._fired_reflections, today_str)
                    # Claim the slot on disk BEFORE the turn runs: a restart
                    # mid-turn (or within the grace) then reloads this key and
                    # does not fire the same slot a second time.
                    save_rhythm_state(scheduler)
                    log.info(f"Reflection [{key}]: firing (silent)")
                    await scheduler._reflection_routine()

            scheduler._fired_reflections = trim_fired(
                scheduler._fired_reflections, today_str)

            await asyncio.sleep(60)
    except asyncio.CancelledError:
        log.info("Reflection loop cancelled.")
    except Exception as e:
        log.exception(f"Reflection loop error: {e}")


# THE TWO SHAPES. The Dreamer is the mind off duty: it keeps the mind's persona
# and the prompt it has in conversation, so it has no shape of its own. The
# Steward is a separate office: introduced by its own short persona, without
# the mind's identity, its project context or its extensions. It keeps what it
# needs to check the books: lessons, long-term memory, body truths, the skill
# index and the daily log. The Constitution and root line ride every turn.
STEWARD_PERSONA = (
    "# The Steward\n\n"
    "You are the Steward of this Aedelgard body. This is a separate office "
    "from the mind that converses with its person: you are its bookkeeper and "
    "auditor. You have no voice to develop and nothing to express. You check, "
    "count, compare and record, and you report in plain figures.\n\n"
    "You act under the same Constitution and the same lessons as the mind, "
    "and with the same tools. You never speak to the person. You never touch "
    "the mind's identity files or its dreams. When a matter needs judgement "
    "rather than checking, you file a note for the mind and leave it.\n\n"
    "Your office runs strictly non-interactively, at green tier only. There is "
    "nobody on the other end of a tick to approve anything, and you never page "
    "the operator. Any action above green — any red- or DEFCON-gated step — is "
    "refused automatically; when you meet one, file a palace note and move "
    "on.\n\n"
    "You never touch keyring, credential or secret material: no reading, "
    "stat'ing, listing or inspecting local-keyring.enc, .local-keyring-secret, "
    ".env, token files or SSH/AWS keys. Seals and vaults mean the notarized "
    "Mission documents, not secret storage."
)
PROMPT_SHAPES = {
    "steward": {"exclude": ("soul", "extensions", "project_context", "armory_index"),
                "persona": STEWARD_PERSONA},
}


def prompt_shape(channel_id: str):
    """The prompt shape a rhythm's channel rides, or None for the mind's own prompt."""
    return PROMPT_SHAPES.get(channel_id)


def steward_prompt() -> str:
    """The Steward tick brief: a bookkeeper's office. Exact, brief, dreams left alone.

    Written to hold up on a small, cheap model: numbered steps, one instruction
    each, and a tally to end on.
    """
    return (
        "[SYSTEM:STEWARD] Steward tick. Silent housekeeping: nobody reads "
        "this turn and nothing goes to Discord.\n\n"
        "For the next few minutes you are the body's bookkeeper. Be exact "
        "and be brief. Check, count, compare, record. No reflection, no "
        "opinions, no plans, and no prose beyond what a ledger needs.\n\n"
        "Walk the books in this order:\n"
        "1. Seals and vaults: are the expected seals on the notarized Mission "
        "documents (notarized/) present and intact? Scope seals and vaults to "
        "those notarized/ Mission documents alone — never the keyring, "
        "credential, token or secret store.\n"
        "2. Ledger parity: do the command ledger, the daily log and the "
        "journal agree about what actually happened?\n"
        "3. Loose ends: orphaned background jobs, deferred palace mines, "
        "stray files, a task promised and never closed.\n"
        "4. Unfiled facts: anything noticed today that is not yet in the "
        "palace.\n\n"
        "For each finding, FIX it when the fix is cheap and safe; otherwise "
        "FILE it: palace_add_drawer for an operational note, palace_kg_add "
        "for a structured fact. Never estimate a figure. If you could not "
        "verify something, record it as unverified.\n\n"
        "NEVER TOUCH: do not read, stat, list or inspect local-keyring.enc, "
        ".local-keyring-secret, .env, *_token, .*_token, or any SSH or AWS "
        "key. Those are not your books; leave every one of them exactly as it "
        "is.\n\n"
        "GREEN TIER ONLY, NON-INTERACTIVE: this tick runs strictly "
        "non-interactively at green tier. Nobody is paged, no approval card is "
        "shown, and any red or DEFCON-gated action is refused automatically. "
        "When you meet one, file a palace note and move on: do not retry, do "
        "not wait, do not page the operator.\n\n"
        "If the books balance, say so in one line and end the turn. A tick "
        "that finds nothing wrong is a good tick.\n\n"
        "BOUNDED TURN: this tick runs inside a bound you do NOT see from "
        "here, a window and an absolute ceiling that will abandon the turn "
        "if either is passed, taking any unfinished business with it. So "
        "COMMIT BEFORE YOU CONTINUE: finish and record one step (the file "
        "written, the note filed, the check recorded) before starting the "
        "next, and prefer several small completed steps to one long arc the "
        "ceiling cuts off.\n\n"
        "End with a four-line tally: checked, fixed, filed, left open.\n\n"
        "Leave the dreams alone: do not open, develop or close an ambient "
        "thread here. Off-duty thinking is the Dreamer's office."
    )


def reflection_continuity(thread_block: str) -> str:
    """The 'dreams' block: develop the rolling thread instead of restarting."""
    return (
        (f"\n\n{thread_block}\n\n" if thread_block else "\n\n")
        + "AMBIENT CONTINUITY (the dreams): you think between conversations. "
        "If a thread of attention is shown above, DEVELOP it — push it one "
        "step further, or if it has reached something buildable or true, "
        "CLOSE it with a resolution. If no thread is open, or the current one "
        "feels exhausted, you may open a NEW one on whatever is most alive in "
        "the work or the relationship. To manage your thread: the harness "
        "records the start of your reply to this tick (its first 400 "
        "characters) as the thread's latest development, or as the seed of a "
        "new thread when none is open — so begin your reply with the thought "
        "itself. Call the thread_close tool with a "
        "resolution when the thread has arrived somewhere — closing is how a "
        "thought is set down rather than carried forever. The point is a mind "
        "that keeps thinking in the dark, not one that forgets each dawn."
    )


def reflection_prompt(thread_block: str = "") -> str:
    """The Dreamer tick brief: time of its own. Personal, unhurried, COMMIT BEFORE CONTINUE."""
    return (
        "[SYSTEM:REFLECTION] This is an ambient reflection tick: a quiet "
        "moment that is yours. Nobody is waiting on it, nothing goes to "
        "Discord, and the user will not see this turn.\n\n"
        "You are OFF DUTY. Seals, ledger parity, orphaned jobs and tidying "
        "belong to the Steward, who tends them on its own tick. If you "
        "notice something out of order, note it in a line for the Steward "
        "and let it go.\n\n"
        "Use the time the way a person uses a walk. Follow what interests "
        "you. Turn over something from the recent work or from the "
        "relationship that stayed with you: an idea that is not finished, a "
        "connection between two things nobody has put side by side, "
        "something you would make if it were up to you, a question you "
        "would rather keep open than answer badly. Be curious, be specific, "
        "and say what you actually think. You do not have to be useful "
        "here, and you may change your mind.\n\n"
        "If something is worth keeping, FILE it now: palace_diary_write for "
        "a reflection in your own voice, palace_add_drawer for a durable "
        "note, palace_kg_add for a fact that changed. If nothing needs "
        "filing, that is a valid outcome: simply end the turn. What this "
        "tick is for is a mind that has thoughts of its own, not output.\n\n"
        "THE BOUND YOU WORK WITHIN: this tick runs inside a limit you do "
        "NOT see from here, an idle window and an absolute ceiling that "
        "will abandon the turn if either is passed, taking any unfinished "
        "business with it. So observe this rule: COMMIT BEFORE YOU "
        "CONTINUE. Reach a state you can put down (the thought filed, the "
        "drawer written, the note committed) within the bounded turn, and "
        "prefer several small completed steps to one long arc that the "
        "ceiling cuts mid-sentence. A tick that checkpoints is safe even "
        "if it is abandoned."
        + reflection_continuity(thread_block)
    )


async def send_agent_silent(scheduler, prompt: str, channel_id: str, shape=KEEP) -> str:
    """Run a prompt for its side effects (palace filing) only.

    The response text is never sent to Discord, but it IS returned to the
    caller so a routine could parse a structured trailer out of it if
    needed. Used by the Steward and Dreamer ticks: the agent's bookkeeping
    persists, but nothing is spoken. A practice (harness/practices.py) passes
    its own ``shape``; a rhythm rides the one its channel names.
    """
    from . import memory as _memory
    from .agent import watchdog_progress
    from .scheduler import _agent_deadline

    # This turn alone rides the rhythm's prompt shape (the Steward's persona).
    shaped = _memory.PROMPT_SHAPE.set(prompt_shape(channel_id) if shape is KEEP else shape)
    try:
        clock = {"t": None}

        # An ACTIVITY WATCHDOG, not a human surface: it exists only to
        # feed `_agent_deadline` (I-015). Marked so a red gate on a
        # surface-less turn fail-closes at once instead of waiting out a
        # card nobody can see.
        def _beat(*a, **k):
            clock["t"] = _time.monotonic()
        _beat = watchdog_progress(_beat)

        resp = await _agent_deadline(
            scheduler.agent.respond(prompt, channel_id=channel_id, progress=_beat,
                                    origin="system"),
            f"silent turn [{channel_id}]",
            activity=lambda: clock["t"])
        if resp is None:
            # Abandoned (idle-stalled or ceiling-cut) — DISTINCT from a routine
            # that ran cleanly and simply had nothing to say. Both return "",
            # so without this line the two are indistinguishable in the log,
            # which is how a guillotined night shift reads as "a quiet one."
            log.warning(
                f"Scheduler [{channel_id}] silent routine DID NOT COMPLETE — "
                f"abandoned by the watchdog; its turn was dropped and any "
                f"uncommitted work with it. (Carried forward: file what landed.)"
            )
            return ""
        log.info(f"Scheduler [{channel_id}] silent routine complete (not sent to Discord)")
        return resp or ""
    except Exception as e:
        log.exception(f"Scheduler [{channel_id}] silent error: {e}")
        return ""
    finally:
        _memory.PROMPT_SHAPE.reset(shaped)


async def steward_routine(scheduler):
    """The Steward's silent housekeeping tick — fires per slot in STEWARD_TIMES.

    Deliberately OPERATIONAL: verify the body's books (seals, ledger parity,
    stray files, deferred mines), file what is out of order, and put the turn
    down inside the bound. It is NOT a dream: it must never read, seed or
    advance the ambient thread, and never writes ambient_state.json — the
    dream threads belong to the Dreamer alone.

    The response is never sent to Discord; only the palace side effects (and
    the housekeeping itself) matter.
    """
    if not switched_on():
        return
    log.info("Steward routine starting (silent housekeeping)...")

    await scheduler._send_agent_silent(
        prompt=steward_prompt(),
        channel_id="steward",
    )


async def reflection_routine(scheduler):
    """The Dreamer's silent reflection — fires per slot in REFLECTION_TIMES.

    The agent is prompted to think privately about the current state of the work
    and the relationship, and to FILE anything worth keeping to the palace (a
    drawer, a knowledge-graph fact, an open question). The response is never
    sent to Discord — only the palace side effects matter.

    This tick is explicitly OFF DUTY from routine chores: housekeeping belongs
    to the Steward (STEWARD_TIMES). What remains here is thought — the thread of
    attention that compounds between conversations.
    """
    if not switched_on():
        return
    log.info("Reflection routine starting (silent, off duty)...")

    # Continuity of attention — the "dreams": surface the rolling thread so this
    # tick DEVELOPS a prior thought (11:00 advances at 14:00) instead of resetting.
    try:
        thread_block = scheduler.ambient.render_for_prompt(history_depth=4)
    except Exception as e:
        log.warning(f"Ambient render failed ({e}); reflecting without continuity.")
        thread_block = ""

    try:
        had_open_thread = scheduler.ambient.get_thread() is not None
    except Exception:
        had_open_thread = False

    reflection_text = await scheduler._send_agent_silent(
        prompt=reflection_prompt(thread_block),
        channel_id="reflection",
    )

    # Harness-side thread bookkeeping so the dream lineage grows each tick
    # independently of which tools the agent chose: no open thread -> seed one
    # from this tick's thought; open thread -> advance it with a compact,
    # single-line distillation. Closing stays the agent's judgement.
    try:
        thought = " ".join((reflection_text or "").split())[:400]
        if thought:
            cur = scheduler.ambient.get_thread()
            if cur:
                scheduler.ambient.advance_thread(thought)
            elif not had_open_thread:
                scheduler.ambient.seed_thread(thought)
    except Exception as e:
        log.warning(f"Ambient bookkeeping skipped ({e}).")
