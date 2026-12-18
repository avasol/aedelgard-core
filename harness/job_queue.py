"""JOB QUEUE — background job notices, one mind-turn at a time.

A background job (a build, a narration run, a drone task) reports in from a
place that is not the conversation: a webhook, a watcher thread, an external
script. Each report is a short prompt the agent speaks about, and two reports
arriving together must never run two agent turns at once — the mind is serial,
and one turn at a time is what keeps that record honest.

This module owns ONE queue and ONE drain task per scheduler:

  * ``enqueue_job`` validates the prompt, appends it FIFO, and makes sure the
    single serialized ``run_job_queue`` task is running — on the scheduler's
    captured loop when the caller is a thread (a Flask request handler), on
    the running loop when the caller is coroutine code.
  * ``run_job_queue`` pops one item at a time and hands it to
    ``scheduler._send_agent_message(prompt=..., channel_id="job")`` — the
    caller's words verbatim, with no eager or restart preamble bolted on.
    ``channel_id="job"`` is what gives the delivery the Job event identity.
  * ``wait_for_foreground_idle`` honours ``wait_idle``: a notice queued while
    the person is mid-conversation waits for that turn to settle (bounded, and
    never swallowed), while a Steward or Dreamer rhythm never blocks it — those
    are the body's own background work, not the conversation.

Nothing here imports Discord and nothing here speaks to the hub directly:
delivery stays the scheduler's business. Keeping the queue in its own module
also keeps ``harness/scheduler.py`` below its code-health line ceiling.
"""
from __future__ import annotations

import asyncio
import collections
import concurrent.futures
import json
import logging
from pathlib import Path

from . import background_turns
from .atomic_write import write_text_atomic

log = logging.getLogger("aedelgard.job_queue")

# How often the drain task re-checks whether the foreground turn has settled.
JOB_IDLE_POLL_SECONDS = 0.25
# Upper bound on that wait: a queued notice must eventually run, or it is lost.
JOB_IDLE_MAX_WAIT_SECONDS = 600.0
# Waiting notices are kept here (beside scheduler_state.json) until spoken.
QUEUE_FILE_NAME = "job_queue.json"


def init_queue(scheduler) -> None:
    """Install the queue and the drain-task slot on ``scheduler`` (idempotent)."""
    if not isinstance(getattr(scheduler, "_job_queue", None), collections.deque):
        scheduler._job_queue = collections.deque()
    if not hasattr(scheduler, "_job_task"):
        scheduler._job_task = None


def _queue_path(scheduler):
    """``job_queue.json`` beside ``scheduler_state.json``, or None (bare test objects)."""
    state = getattr(scheduler, "_state_path", None)
    return Path(state).with_name(QUEUE_FILE_NAME) if state else None


def _persist(scheduler) -> None:
    """Write the waiting notices to disk so a restart still speaks them. Never raises."""
    path = _queue_path(scheduler)
    if path is None:
        return
    try:
        if scheduler._job_queue:
            write_text_atomic(path, json.dumps(list(scheduler._job_queue), indent=2))
        elif path.exists():
            path.unlink()
    except Exception as e:
        log.warning(f"Job queue could not be saved: {e}")


def _restore(scheduler) -> None:
    """Load the notices saved on disk. Never raises.

    Every change to the queue is written through, so the file holds everything
    in memory plus what a restart cut off: it REPLACES the in-memory queue.
    """
    path = _queue_path(scheduler)
    if path is None or not path.exists():
        return
    try:
        saved = [i for i in json.loads(path.read_text(encoding="utf-8"))
                 if isinstance(i, dict) and isinstance(i.get("prompt"), str)]
    except Exception as e:
        log.warning(f"Job queue file unreadable, left in place: {e}")
        return
    scheduler._job_queue.clear()
    scheduler._job_queue.extend(saved)
    if saved:
        log.info(f"Job queue: {len(saved)} notice(s) waiting on disk re-queued.")


def is_foreground_busy(agent) -> bool:
    """True while a FOREGROUND (conversation) turn holds the mind.

    Read from the agent's own live maps through ``background_turns.split``, so
    a Steward or Dreamer rhythm — background work the person did not ask for
    in this moment — never makes a job notice wait.
    """
    try:
        return bool(background_turns.split(agent)[0])
    except Exception:
        return False


async def wait_for_foreground_idle(
    agent,
    *,
    poll_seconds: float = JOB_IDLE_POLL_SECONDS,
    max_wait_seconds: float = JOB_IDLE_MAX_WAIT_SECONDS,
    sleep_fn=asyncio.sleep,
) -> bool:
    """Poll until no foreground turn is live, bounded by ``max_wait_seconds``.

    Returns True when the mind went idle, False when the bound was hit. The
    caller still runs the job on a bound hit: a queued notice is never
    swallowed just because the conversation would not end.
    """
    waited = 0.0
    while is_foreground_busy(agent):
        if waited >= max_wait_seconds:
            log.warning(
                f"Job notice: a foreground turn still holds the mind after "
                f"{waited:.0f}s (bound {max_wait_seconds:.0f}s) — running the "
                f"notice anyway so it is not swallowed."
            )
            return False
        await sleep_fn(poll_seconds)
        waited += poll_seconds
    if waited:
        log.info(f"Job notice: waited {waited:.0f}s for the live turn to settle.")
    return True


def enqueue_job(scheduler, prompt: str, *, job=None, wait_idle: bool = True) -> dict:
    """Queue one job notice and make sure the single drain task is running.

    ``prompt`` is passed to the agent verbatim — this is the caller's report,
    not a template. ``job`` is an opaque label kept for the caller's own
    bookkeeping. ``wait_idle`` asks the drain task to wait for a foreground
    turn to settle before this notice is spoken.
    """
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("A job notice needs a non-empty prompt.")
    init_queue(scheduler)
    scheduler._job_queue.append(
        {"prompt": prompt, "job": job, "wait_idle": bool(wait_idle)})
    _persist(scheduler)
    result = {
        "queued": True,
        "event": "job",
        "job": job,
        "wait_idle": bool(wait_idle),
        "depth": len(scheduler._job_queue),
    }
    kick(scheduler)
    return result


def kick(scheduler) -> None:
    """Start the one drain task if it is not already running (never raises)."""
    init_queue(scheduler)
    task = scheduler._job_task
    done = getattr(task, "done", None)
    if task is not None and callable(done) and not done():
        return  # one drain at a time, always
    if not scheduler._job_queue:
        return
    coro = run_job_queue(scheduler)
    loop = getattr(scheduler, "_loop", None)
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    try:
        if running is not None:
            scheduler._job_task = running.create_task(coro)
        elif loop is not None and loop.is_running():
            # Called from a thread with no loop of its own (Tower, a webhook).
            scheduler._job_task = asyncio.run_coroutine_threadsafe(coro, loop)
        else:
            coro.close()
            log.info("Job notice queued; no running loop yet — it drains at boot.")
    except Exception as e:
        coro.close()
        log.warning(f"Job queue could not be started: {e}")


async def run_job_queue(scheduler) -> None:
    """Drain queued job notices FIFO, ONE agent turn at a time, in this task."""
    init_queue(scheduler)
    try:
        while scheduler._job_queue:
            # Peek, speak, THEN drop: a notice cut off by shutdown stays at the
            # head of the queue (and on disk), so the next boot speaks it.
            item = scheduler._job_queue[0]
            await _run_one(scheduler, item)
            if scheduler._job_queue and scheduler._job_queue[0] is item:
                scheduler._job_queue.popleft()
            _persist(scheduler)
    except asyncio.CancelledError:
        log.info("Job queue cancelled (queued notices stay queued).")
        raise
    finally:
        cur = getattr(scheduler, "_job_task", None)
        if cur is asyncio.current_task() or isinstance(cur, concurrent.futures.Future):
            scheduler._job_task = None
    if scheduler._job_queue:
        # A notice landed as the drain closed its loop: start a fresh drain.
        kick(scheduler)


async def _run_one(scheduler, item) -> None:
    """Speak one queued notice through the scheduler's ordinary turn path."""
    if item.get("wait_idle"):
        await wait_for_foreground_idle(getattr(scheduler, "agent", None))
    try:
        ok = await scheduler._send_agent_message(
            prompt=item["prompt"], channel_id="job")
    except asyncio.CancelledError:
        raise
    except Exception as e:
        log.exception(f"Job notice [{item.get('job')}] failed: {e}")
        return
    if not ok:
        log.warning(f"Job notice [{item.get('job')}] was not delivered; "
                    f"the queue moves on.")


def boot(scheduler) -> None:
    """Boot the job side of the scheduler: the watcher, then any queued notices.

    On a Tower-only body nothing else starts the marker watcher, so the
    scheduler owns it. A watcher already running (a face started it first) is
    left alone, and draining is a no-op when the queue is empty.
    """
    watcher = getattr(getattr(scheduler, "agent", None), "job_watcher", None)
    start = getattr(watcher, "start", None)
    task = getattr(watcher, "_task", None)
    done = getattr(task, "done", None)
    already = task is not None and callable(done) and not done()
    if callable(start) and not already:
        try:
            start()
        except Exception as e:
            log.warning(f"Job watcher could not be started: {e}")
    init_queue(scheduler)
    _restore(scheduler)
    kick(scheduler)
