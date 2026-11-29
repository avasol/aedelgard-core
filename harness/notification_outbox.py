"""N2a — durable outbox primitive (isolated before scheduler wiring).

A deliberately small, synchronous store of delivery facts. It knows nothing
about transports, models or the scheduler: callers enqueue an immutable
notification envelope, then hand back a structured receipt (see
``ChannelHub.deliver_receipt``) and the outbox folds it into the durable record.

Design notes:

* Every record is one SHA256-named JSON file under the root. Untrusted ids are
  never used as paths, so ``"../escape/1"`` hashes into the root like anything
  else.
* All operations for a given resolved root share one process lock, and files are
  replaced atomically (temp file + ``fsync`` + ``os.replace`` + directory fsync).
* Reads validate the full twelve-field shape and the filename identity; a
  malformed or foreign file is skipped with a warning and never overwritten.
* Partial successes are sticky: once recorded locally, or once an external
  delivery is acknowledged, later receipts cannot un-record them.
* Delivery is at-least-once. A crash between send and ack leaves the record
  pending, so retry is intentional and exactly-once is never promised.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import threading
import time
import warnings
from pathlib import Path

logger = logging.getLogger(__name__)

# The complete record shape. Everything here is required on read; the nullable
# fields (event, target, source_id) must still be present, just null.
FIELDS = (
    "id",
    "message",
    "event",
    "target",
    "source_id",
    "created_at",
    "updated_at",
    "attempts",
    "local_recorded",
    "external_status",
    "state",
    "next_attempt_at",
)

EXTERNAL_STATUSES = ("pending", "not_configured", "delivered", "failed")
STATES = ("pending", "complete", "needs_attention")
RECEIPT_STATUSES = ("not_configured", "delivered", "failed")

# Beyond this magnitude a timestamp is treated as overflow/corruption rather
# than a real clock reading.
MAX_TIME = 2 ** 63 - 1
MAX_ATTEMPTS = 10 ** 9
BACKOFF_CAP = 300.0

# Private sentinel distinguishing an omitted ``conversation`` (legacy envelope,
# field absent) from an explicit value, including an explicit ``None`` which is
# rejected. Never serialized.
_UNSET = object()

_REGISTRY = {}
_REGISTRY_LOCK = threading.Lock()


def _root_lock(root):
    key = str(Path(root).resolve())
    with _REGISTRY_LOCK:
        lock = _REGISTRY.get(key)
        if lock is None:
            lock = threading.Lock()
            _REGISTRY[key] = lock
        return lock


def _valid_time(value):
    """True for a real, finite, non-bool timestamp within our bound."""
    if isinstance(value, bool):
        return False
    if not isinstance(value, (int, float)):
        return False
    if isinstance(value, float) and not math.isfinite(value):
        return False
    return abs(value) <= MAX_TIME


def _valid_optional_str(value):
    return value is None or (isinstance(value, str) and bool(value))


def _validate_receipt(receipt, bound_target):
    """Structural + semantic receipt validation. Raises ValueError, no writes."""
    if not isinstance(receipt, dict):
        raise ValueError("receipt must be a mapping")
    local = receipt.get("local_recorded")
    if not isinstance(local, bool):
        raise ValueError("receipt local_recorded must be a boolean")
    status = receipt.get("external_status")
    if not isinstance(status, str) or status not in RECEIPT_STATUSES:
        raise ValueError("receipt external_status is not a known status")
    etarget = receipt.get("external_target")
    if etarget is not None and (not isinstance(etarget, str) or not etarget):
        raise ValueError("receipt external_target must be null or a nonempty string")
    delivered = receipt.get("external_delivered")
    if not isinstance(delivered, list):
        raise ValueError("receipt external_delivered must be a list")
    for name in delivered:
        if not isinstance(name, str) or not name:
            raise ValueError("receipt external_delivered entries must be names")

    if status == "delivered":
        # Delivering to nobody, or to a target other than the bound one, is a
        # reroute or an unsupported claim.
        if bound_target is None or etarget != bound_target:
            raise ValueError("delivered receipt must name the bound target")
        if bound_target not in delivered:
            raise ValueError("delivered receipt must include the bound target")
    elif status == "not_configured":
        if etarget is not None:
            raise ValueError("not_configured receipt cannot name a transport")
        if delivered:
            raise ValueError("not_configured receipt cannot claim deliveries")
    else:  # failed
        if etarget is not None and etarget != bound_target:
            raise ValueError("failed receipt cannot name another target")
        if delivered:
            raise ValueError("failed receipt cannot claim deliveries")


def _backoff(attempts):
    """Exponential backoff, capped, with a bounded exponent to avoid overflow."""
    return min(BACKOFF_CAP, float(2 ** min(attempts, 30)))


class Outbox:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = _root_lock(self.root)

    # ── files ────────────────────────────────────────────────────────────
    def _path(self, notification_id):
        name = hashlib.sha256(notification_id.encode("utf-8")).hexdigest() + ".json"
        return self.root / name

    def _read(self, path):
        """Return the validated record, or None when the file is absent."""
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return None
        try:
            record = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            raise ValueError("corrupt notification record: %s" % path.name) from exc
        if not isinstance(record, dict):
            raise ValueError("corrupt notification record: %s" % path.name)
        if any(field not in record for field in FIELDS):
            raise ValueError("corrupt notification record: %s" % path.name)
        nid = record["id"]
        if not isinstance(nid, str) or not nid:
            raise ValueError("corrupt notification record: %s" % path.name)
        if hashlib.sha256(nid.encode("utf-8")).hexdigest() != path.stem:
            raise ValueError("corrupt notification record: %s" % path.name)
        if not isinstance(record["message"], str) or not record["message"]:
            raise ValueError("corrupt notification record: %s" % path.name)
        if not _valid_optional_str(record["event"]):
            raise ValueError("corrupt notification record: %s" % path.name)
        if not _valid_optional_str(record["target"]):
            raise ValueError("corrupt notification record: %s" % path.name)
        if not _valid_optional_str(record["source_id"]):
            raise ValueError("corrupt notification record: %s" % path.name)
        # N2c2: ``conversation`` is optional. Old envelopes lacking the field
        # remain valid; a present but invalid value is corrupt, never silently
        # treated as legacy.
        if "conversation" in record:
            conv = record["conversation"]
            if not isinstance(conv, str) or not conv:
                raise ValueError("corrupt notification record: %s" % path.name)
        if not _valid_time(record["created_at"]) or not _valid_time(record["updated_at"]):
            raise ValueError("corrupt notification record: %s" % path.name)
        if not _valid_time(record["next_attempt_at"]):
            raise ValueError("corrupt notification record: %s" % path.name)
        attempts = record["attempts"]
        if isinstance(attempts, bool) or not isinstance(attempts, int):
            raise ValueError("corrupt notification record: %s" % path.name)
        if attempts < 0 or attempts > MAX_ATTEMPTS:
            raise ValueError("corrupt notification record: %s" % path.name)
        if not isinstance(record["local_recorded"], bool):
            raise ValueError("corrupt notification record: %s" % path.name)
        if record["external_status"] not in EXTERNAL_STATUSES:
            raise ValueError("corrupt notification record: %s" % path.name)
        if record["state"] not in STATES:
            raise ValueError("corrupt notification record: %s" % path.name)
        return record

    def _skip(self, path, exc):
        message = "skipping corrupt notification record %s: %s" % (path.name, exc)
        logger.warning(message)
        warnings.warn(message, RuntimeWarning, stacklevel=3)

    def _write(self, path, record):
        tmp = path.with_name(path.name + ".tmp")
        try:
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(record, handle)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, path)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        try:
            dir_fd = os.open(str(path.parent), os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(dir_fd)
        except OSError:
            pass
        finally:
            os.close(dir_fd)

    # ── API ──────────────────────────────────────────────────────────────
    def enqueue(self, notification_id, message, event=None, target=None, source_id=None,
                *, conversation=_UNSET):
        """Persist one immutable notification envelope. Idempotent per content.

        ``conversation`` is an optional keyword-only scope (SPEC N2c2). Omitted
        preserves legacy envelopes with no field; an explicit nonempty string is
        persisted and becomes part of the immutable identity. Omission may not
        downgrade a scoped record and vice versa.
        """
        if not isinstance(notification_id, str) or not notification_id:
            raise ValueError("notification id must be a nonempty string")
        if not isinstance(message, str) or not message:
            raise ValueError("message must be a nonempty string")
        if not _valid_optional_str(event):
            raise ValueError("event must be null or a nonempty string")
        if not _valid_optional_str(target):
            raise ValueError("target must be null or a nonempty string")
        if not _valid_optional_str(source_id):
            raise ValueError("source_id must be null or a nonempty string")
        scoped = conversation is not _UNSET
        if scoped and (not isinstance(conversation, str) or not conversation):
            raise ValueError("conversation must be a nonempty string")
        path = self._path(notification_id)
        with self._lock:
            existing = self._read(path)
            if existing is not None:
                existing_conv = existing["conversation"] if "conversation" in existing else _UNSET
                proposed_conv = conversation if scoped else _UNSET
                same = (
                    existing["message"] == message
                    and existing["event"] == event
                    and existing["target"] == target
                    and existing["source_id"] == source_id
                    and existing_conv == proposed_conv
                )
                if not same:
                    raise ValueError(
                        "notification id already bound to different content"
                    )
                return existing
            now = time.time()
            external_status = "not_configured" if target is None else "pending"
            record = {
                "id": notification_id,
                "message": message,
                "event": event,
                "target": target,
                "source_id": source_id,
                "created_at": now,
                "updated_at": now,
                "attempts": 0,
                "local_recorded": False,
                "external_status": external_status,
                "state": "pending",
                "next_attempt_at": now,
            }
            if scoped:
                record["conversation"] = conversation
            self._write(path, record)
            return record

    def get(self, notification_id):
        """Return the validated record, or None when absent or corrupt."""
        if not isinstance(notification_id, str) or not notification_id:
            return None
        with self._lock:
            try:
                return self._read(self._path(notification_id))
            except ValueError as exc:
                self._skip(self._path(notification_id), exc)
                return None

    def pending(self, now):
        """Due pending records, oldest first; corrupt files are skipped."""
        out = []
        with self._lock:
            for path in sorted(self.root.glob("*.json")):
                try:
                    record = self._read(path)
                except ValueError as exc:
                    self._skip(path, exc)
                    continue
                if record is None:
                    continue
                if record["state"] != "pending":
                    continue
                if record["next_attempt_at"] > now:
                    continue
                out.append(record)
        out.sort(key=lambda record: (record["next_attempt_at"], record["id"]))
        return out

    def record(self, notification_id, receipt, now):
        """Fold one receipt into the durable record. Validates before writing."""
        if not _valid_time(now):
            raise ValueError("now must be a finite, bounded timestamp")
        if not isinstance(notification_id, str) or not notification_id:
            raise ValueError("notification id must be a nonempty string")
        path = self._path(notification_id)
        with self._lock:
            existing = self._read(path)
            if existing is None:
                raise ValueError("unknown notification id")
            _validate_receipt(receipt, existing["target"])

            local_recorded = existing["local_recorded"] or receipt["local_recorded"]
            if receipt["external_status"] == "delivered" or existing["external_status"] == "delivered":
                external_status = "delivered"
            else:
                external_status = receipt["external_status"]

            attempts = existing["attempts"] + 1
            if existing["target"] is None:
                complete = local_recorded
            else:
                complete = local_recorded and external_status == "delivered"

            if complete:
                state = "complete"
            elif attempts >= 5:
                state = "needs_attention"
            else:
                state = "pending"

            record = dict(existing)
            record["local_recorded"] = local_recorded
            record["external_status"] = external_status
            record["attempts"] = attempts
            record["state"] = state
            record["updated_at"] = now
            if complete:
                record["next_attempt_at"] = now
            else:
                record["next_attempt_at"] = min(now + _backoff(attempts), MAX_TIME)
            self._write(path, record)
            return record
