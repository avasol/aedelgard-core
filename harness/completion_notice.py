"""N2b-1 — immediate, deterministic 'worker finished; review pending' notice.

When a drone completion marker is claimed, a short factual notice goes out
through the durable outbox BEFORE the model review runs, so a failed or slow
review (quota, crash) can never hide that the worker finished. The notice
carries no worker-authored text; delivery is idempotent per job id; failures
stay pending in the outbox for retry.

T3: markers carrying a convoy are collapsed into ONE notice per convoy per set
of finished jobs; convoy names must match the same id regex, else those markers
fall back to their per-job notices.

The stalled-review notice and the marker bookkeeping the drone bell does around a
claimed marker (recover orphans, restore on a failed turn, deliver for good on
success) live here too, so the bell loop stays a loop and wording stays in one place.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re

from . import notification_pump

log = logging.getLogger("aedelgard.scheduler")

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_KNOWN_VERDICTS = frozenset({"pass", "fail", "error", "refused", "timeout", "cancelled"})


def _safe_id(value):
    return isinstance(value, str) and bool(_ID_RE.match(value))


def _safe_verdict(value):
    return isinstance(value, str) and value in _KNOWN_VERDICTS


def notice_text(marker) -> str:
    """Deterministic, factual completion notice carrying no worker text."""
    if not isinstance(marker, dict):
        marker = {}
    job_id = marker.get("id")
    if not _safe_id(job_id):
        job_id = "unknown"
    verdict = marker.get("verdict")
    if not _safe_verdict(verdict):
        verdict = "unknown"
    return (
        f"Worker job {job_id} finished \u2014 verdict: {verdict} "
        "(the worker's own claim, not yet verified). Review pending."
    )


def convoy_notice_text(convoy, markers, still_running=0) -> str:
    """Deterministic, factual convoy completion notice (no worker text)."""
    items = []
    for marker in markers or []:
        try:
            job_id = marker.get("id")
            verdict = marker.get("verdict")
        except Exception:
            continue
        if not _safe_id(job_id):
            continue
        if not _safe_verdict(verdict):
            verdict = "unknown"
        items.append((job_id, verdict))
    items.sort(key=lambda pair: pair[0])
    count = len(items)
    verdicts = ", ".join(verdict for _, verdict in items)
    worker = "worker" if count == 1 else "workers"
    text = (
        f"Convoy {convoy}: {count} {worker} finished \u2014 verdicts: {verdicts} "
        "(the workers' own claims, not yet verified)."
    )
    if isinstance(still_running, int) and still_running > 0:
        text += f" {still_running} still running."
    return text + " Review pending."


def _still_running(convoy) -> int:
    try:
        from . import drone_service

        return len(drone_service.convoy_running(convoy))
    except Exception:
        return 0


async def announce(markers, outbox, hub, *, now, target) -> list:
    """Enqueue one notice per job (and one per convoy), then drain due records."""
    per_job = []
    convoys = {}
    convoy_order = []
    for marker in markers or []:
        try:
            job_id = marker.get("id")
            convoy = marker.get("convoy")
        except Exception:
            continue
        if not _safe_id(job_id):
            continue
        if _safe_id(convoy):
            if convoy not in convoys:
                convoys[convoy] = []
                convoy_order.append(convoy)
            convoys[convoy].append(marker)
        else:
            per_job.append(marker)

    ids = []
    for marker in per_job:
        job_id = marker["id"]
        notification_id = "drone-finished:" + job_id
        try:
            outbox.enqueue(
                notification_id,
                notice_text(marker),
                event="drone",
                target=target,
                source_id=job_id,
            )
        except Exception as exc:
            log.warning(f"Drone finished notice enqueue failed for {notification_id}: {exc}")
            continue
        ids.append(notification_id)

    for convoy in convoy_order:
        group = convoys[convoy]
        digest = hashlib.sha256(
            ",".join(sorted(m["id"] for m in group)).encode()
        ).hexdigest()[:12]
        notification_id = f"convoy-finished:{convoy}:{digest}"
        text = convoy_notice_text(convoy, group, still_running=_still_running(convoy))
        try:
            outbox.enqueue(
                notification_id,
                text,
                event="drone",
                target=target,
                source_id=convoy,
            )
        except Exception as exc:
            log.warning(f"Convoy finished notice enqueue failed for {notification_id}: {exc}")
            continue
        ids.append(notification_id)

    try:
        await notification_pump.drain(outbox, hub, now=now)
    except Exception as exc:
        log.warning(f"Drone finished notice drain failed: {exc}")
    return ids


# ── the stalled-review notice (docs/SPEC_review_hardening.md §6) ──────────────
# A finished worker whose review could not run is surfaced to the person ONCE
# per failure episode: what the body knows — which jobs finished, whether the
# provider is out of credit, the words of the last failure — never a guess.

def retry_duration(retry_in) -> str:
    """Human duration for a backoff delay: whole minutes past a minute, else seconds."""
    try:
        secs = float(retry_in)
    except (TypeError, ValueError):
        secs = 0.0
    return f"{round(secs / 60)} min" if secs >= 60 else f"{round(secs)} s"


def format_review_stalled(job_ids, kind, retry_in, reason=None) -> str:
    """Body-authored text: the jobs that finished, why the review stalled, when it retries."""
    msg = ("⚠ Review stalled — drone job(s) " + ", ".join(str(j) for j in job_ids)
           + " finished, but the review could not run")
    if kind == "quota":
        msg += ": the brain's provider is out of credit"
    if reason:
        reason = str(reason)[:200].strip()
        if reason:
            msg += " (" + reason + ")"
    return msg + (" The workers' output is preserved; retrying in "
                  + retry_duration(retry_in) + ".")


async def notify_review_stalled(deliver_fn, job_ids, kind, retry_in, reason=None):
    """Deliver the stalled-review notice via `deliver_fn` (Scheduler._deliver-shaped:
    body-authored, model=None, "drone" channel). Never raises (but cancels)."""
    try:
        msg = format_review_stalled(job_ids, kind, retry_in, reason)
        await deliver_fn(msg, channel_id="drone", model=None)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        log.warning(f"Drone review-stall notice failed: {exc}")


def claimed_job_ids(claimed) -> list:
    """Job ids of (name, path, marker) claim triples — the marker's id, else the file name."""
    return [marker.get("id") or name[:-5] for name, _path, marker in claimed or []]


async def notify_claimed_stalled(ctx, claimed, kind, retry_in):
    """Ask the scheduler to surface a stalled review once; never breaks the bell."""
    notifier = getattr(ctx, "_notice_review_stalled", None)
    if not callable(notifier):
        return
    try:
        await notifier(claimed_job_ids(claimed), kind, retry_in)
    except Exception as exc:
        log.warning(f"Drone bell review-stall notice failed: {exc}")


async def announce_finished(ctx, markers):
    """Send the immediate 'worker finished; review pending' notice; never breaks the bell."""
    announcer = getattr(ctx, "_announce_drone_finished", None)
    if not callable(announcer):
        return
    try:
        await announcer(list(markers))
    except Exception as exc:
        log.warning(f"Drone bell completion announce failed: {exc}")


# ── marker bookkeeping around a claimed/reviewed marker ──────────────────────

def restore_inflight(done_dir, inflight_dir):
    """Recover orphaned inflight/ markers left behind by an interrupted tick or boot."""
    if not os.path.isdir(inflight_dir):
        return
    for name in sorted(os.listdir(inflight_dir)):
        if not name.endswith(".json"):
            continue
        src = os.path.join(inflight_dir, name)
        if not os.path.isfile(src):
            continue
        try:
            os.replace(src, os.path.join(done_dir, name))
        except OSError as exc:
            log.warning(f"Drone bell could not recover {name}: {exc}")


def restore_claimed(claimed, done_dir, advance=None):
    """Put claimed inflight markers back under done/ so the next tick retries cleanly."""
    for name, inflight_path, marker in claimed or []:
        try:
            os.replace(inflight_path, os.path.join(done_dir, name))
        except FileNotFoundError:
            pass
        if callable(advance):
            advance(marker.get("id") or name[:-5], "result_ready")


def deliver_claimed(claimed, delivered_dir, drone_service, advance=None, settled=None):
    """Move claimed markers to delivered/, forget them, and settle their assignments."""
    os.makedirs(delivered_dir, exist_ok=True)
    done_ids = set(settled or ())
    for name, inflight_path, marker in claimed or []:
        try:
            os.replace(inflight_path, os.path.join(delivered_dir, name))
        except FileNotFoundError:
            pass  # already removed during the turn
        # Delivered for good: forget it from the in-memory waiting set the pill reads.
        drone_service.mark_delivered(name[:-5])
        jid = marker.get("id") or name[:-5]
        # A job the review already settled (e.g. waiting_user) must not advance again.
        if jid not in done_ids and callable(advance):
            advance(jid, "completed")
