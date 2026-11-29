"""N2b delivery pump — async drain of due notifications (isolated slice).

``drain(outbox, hub, *, now)`` walks the records that :meth:`Outbox.pending`
reports as due and hands each one to the transport hub exactly once::

    receipt = await hub.deliver_receipt(
        record["message"], event=record["event"],
        target=record["target"], journal=not record["local_recorded"])

The structured receipt is then folded back into the durable record with
``outbox.record``. The pump never calls a model, never regenerates content and
never rewrites the immutable envelope; it only moves delivery facts forward.

Design notes:

* A record already acknowledged locally is re-sent with ``journal=False`` so the
  sticky local success is not repeated. Remote delivery stays at-least-once.
* An ordinary transport exception (anything but cancellation) is recorded as a
  synthetic *unsuccessful* receipt bound to the saved destination: no success is
  claimed for either side. Other due records still get their turn.
* Cancellation is control flow, not an outcome: it propagates untouched and
  nothing is acknowledged, so the record stays retryable with its attempt count
  unchanged.
* A receipt the outbox rejects (``ValueError``) is an unsuccessful attempt, not
  a zero-attempt loop. Every fact in the rejected receipt is discarded and a
  synthetic failed receipt bound to the saved target is recorded instead. This
  keeps invalid receipts in bounded backoff and lets them reach needs_attention.
* Storage I/O errors are never disguised as delivery success: they propagate.
* No background loop, scheduler edits or UI changes; callers serialize drains.
"""
from __future__ import annotations

import asyncio


def _unsuccessful_receipt(target):
    """A synthetic, always-valid receipt that claims no success at all.

    ``failed`` with no deliveries validates against any bound destination
    (including ``None`` for local-only records) and can never un-record a
    sticky local success already stored on the record.
    """
    return {
        "local_recorded": False,
        "external_delivered": [],
        "external_target": target,
        "external_status": "failed",
    }


async def drain(outbox, hub, *, now):
    """Deliver every due pending record once, folding honest receipts back.

    ``now`` is the caller's clock. ``outbox`` must expose ``pending(now)`` and
    ``record(id, receipt, now)``; ``hub`` must expose
    ``async deliver_receipt(message, event=..., target=..., journal=...)``.
    """
    for record in outbox.pending(now):
        notification_id = record["id"]
        target = record["target"]
        kwargs = {
            "event": record["event"],
            "target": target,
            "journal": not record["local_recorded"],
        }
        # N2c2: forward the conversation scope ONLY when the envelope carries it
        # so legacy records keep the exact old hub call shape.
        if "conversation" in record:
            kwargs["conversation"] = record["conversation"]
        try:
            receipt = await hub.deliver_receipt(record["message"], **kwargs)
        except asyncio.CancelledError:
            # Cancellation is not a delivery outcome: propagate without ack.
            raise
        except Exception:
            # Ordinary transport failure: record an unsuccessful bound attempt
            # and keep going with the other due records.
            outbox.record(notification_id, _unsuccessful_receipt(target), now)
            continue

        try:
            outbox.record(notification_id, receipt, now)
        except ValueError:
            # The hub returned a receipt the outbox refuses: discard ALL of its
            # facts and record a synthetic unsuccessful attempt instead. Storage
            # errors are not ValueError and so still propagate untouched.
            outbox.record(notification_id, _unsuccessful_receipt(target), now)
