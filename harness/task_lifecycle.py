"""Durable scoped assignment facts (N3b).

Trusted-call-site storage for explicit task transitions. Each task is one
SHA256-named JSON file under the store root, replaced atomically under a
process lock shared per resolved root. Records are scoped to the conversation
that owns them; an id can never change conversation. Corrupt files fail closed
(ValueError, originals preserved) rather than reading as idle/ready.

This is not extraction from prose and does no model, scheduler, transport or
UI wiring. The poll endpoint must not call this disk-backed store directly.
"""
import hashlib
import json
import os
import threading
from pathlib import Path

from harness.next_action import PHASES

_REGISTRY = {}
_REGISTRY_LOCK = threading.Lock()

# Phases that survive recovery unchanged; every other phase is an unfinished
# claim whose ownership is no longer established across a restart.
_TERMINAL = ("waiting_user", "completed", "interrupted")


def _root_lock(root):
    key = str(Path(root).resolve())
    with _REGISTRY_LOCK:
        lock = _REGISTRY.get(key)
        if lock is None:
            lock = threading.Lock()
            _REGISTRY[key] = lock
        return lock


class TaskStore:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = _root_lock(self.root)

    # ── files ────────────────────────────────────────────────────────────
    def _path(self, task_id):
        name = hashlib.sha256(task_id.encode("utf-8")).hexdigest() + ".json"
        return self.root / name

    @staticmethod
    def _read(path):
        """Return the validated record, or None when the file is absent."""
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return None
        try:
            record = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError("corrupt task record: %s" % path.name) from exc
        if not isinstance(record, dict):
            raise ValueError("corrupt task record: %s" % path.name)
        task_id = record.get("id")
        conversation = record.get("conversation")
        phase = record.get("phase")
        if not isinstance(task_id, str) or not task_id:
            raise ValueError("corrupt task record: %s" % path.name)
        if not isinstance(conversation, str) or not conversation:
            raise ValueError("corrupt task record: %s" % path.name)
        if phase not in PHASES:
            raise ValueError("corrupt task record: %s" % path.name)
        if hashlib.sha256(task_id.encode("utf-8")).hexdigest() != path.stem:
            raise ValueError("corrupt task record: %s" % path.name)
        return record

    def _write(self, path, record):
        tmp = path.with_name(path.name + ".tmp")
        try:
            tmp.write_text(json.dumps(record), encoding="utf-8")
            os.replace(tmp, path)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise

    # ── API ──────────────────────────────────────────────────────────────
    def put(self, task_id, conversation, phase):
        """Persist one trusted explicit transition. Validates before mutating."""
        if not isinstance(task_id, str) or not task_id:
            raise ValueError("task id must be a nonempty string")
        if not isinstance(conversation, str) or not conversation:
            raise ValueError("conversation must be a nonempty string")
        if not isinstance(phase, str) or phase not in PHASES:
            raise ValueError("phase must be an N3a phase")
        path = self._path(task_id)
        with self._lock:
            existing = self._read(path)
            if existing is not None and existing["conversation"] != conversation:
                raise ValueError("task id already bound to another conversation")
            self._write(path, {
                "id": task_id,
                "conversation": conversation,
                "phase": phase,
            })

    def recover(self):
        """Convert unfinished phases to interrupted; waiting_user/completed stay."""
        with self._lock:
            for path in sorted(self.root.glob("*.json")):
                record = self._read(path)
                if record is None:
                    continue
                if record["phase"] not in _TERMINAL:
                    record["phase"] = "interrupted"
                    self._write(path, record)

    def records(self):
        """Copies of {id, conversation, phase} for all records; corrupt => ValueError."""
        out = []
        with self._lock:
            for path in sorted(self.root.glob("*.json")):
                record = self._read(path)
                if record is None:
                    continue
                out.append({"id": record["id"],
                            "conversation": record["conversation"],
                            "phase": record["phase"]})
        return out

    def snapshot(self, conversation):
        """Copies of {id, phase} for one conversation; no other payload."""
        out = []
        with self._lock:
            for path in sorted(self.root.glob("*.json")):
                record = self._read(path)
                if record is None or record["conversation"] != conversation:
                    continue
                out.append({"id": record["id"], "phase": record["phase"]})
        return out
