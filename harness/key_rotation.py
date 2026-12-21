"""Regenerate and replace the Aedelgard key (SPEC_key_regeneration.md).

Regenerate: ask the service for a new key, hold it as pending until the service
has confirmed it, then make it the key and retire the old one. Replace: adopt a
key that was regenerated on another machine. The wire contract is
aedelgard-service docs/SPEC_key_rotation.md.

Nothing here logs, returns or journals a key. The journal beside `.env` holds
state and times only; keys live where they already lived (`.env`, the ring,
the process environment) plus two ring records, `_aedk_pending` and
`_aedk_retired`, whose field is named `secret` so the ring's environment export
and masked listing skip them.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from pathlib import Path

from harness import device_key as dk
from harness import keyring as kr
from harness import local_keyring as lk

log = logging.getLogger("aedelgard.key_rotation")

JOURNAL_NAME = "key_rotation.json"
PENDING = "_aedk_pending"
RETIRED = "_aedk_retired"
KEY_VAR = "AEDELGARD_AEDK"
# Present in `.env` only between two writes of a legacy-ring promote: the ring
# is sealed under the key that `.env` names, so the old key must stay readable
# until the ring has been re-sealed under the new one.
PREVIOUS_VAR = "AEDELGARD_AEDK_PREVIOUS"
_TIMEOUT = 15.0
#: Registering a device-made key can lose a race (HTTP 409). Each attempt uses a
#: freshly minted key, so a spent token is never retried.
ROTATE_ATTEMPTS = 3
_DEFAULTS = {"state": "idle", "generation": None, "started_at": None,
             "old_key_off_at": None, "keyring_uploaded": None,
             "mind_uploaded": None, "key_refused": False, "refused_at": None}


class RotationError(RuntimeError):
    """A step could not complete; `stage` says which one."""

    def __init__(self, stage: str, message: str):
        super().__init__(message)
        self.stage = stage


class KeyNotAccepted(RuntimeError):
    """The service refuses this key, or it is not an Aedelgard key at all."""


class DifferentMind(RuntimeError):
    """The key belongs to a backup of another mind."""


# ── journal ──────────────────────────────────────────────────────────────

def _journal_path(dotenv_path) -> Path:
    return Path(dotenv_path).resolve().parent / JOURNAL_NAME


def status(dotenv_path) -> dict:
    """State and times of the last regeneration. Never a key."""
    out = dict(_DEFAULTS)
    try:
        data = json.loads(_journal_path(dotenv_path).read_text(encoding="utf-8"))
        out.update({k: data[k] for k in _DEFAULTS if k in data})
    except (OSError, ValueError):
        pass
    return out


def _journal(dotenv_path, **changes) -> dict:
    data = status(dotenv_path)
    data.update(changes)
    _atomic_write(_journal_path(dotenv_path), json.dumps(data, indent=2))
    return data


def _atomic_write(path: Path, text: str) -> None:
    path = Path(path)
    fd, name = tempfile.mkstemp(prefix=".key-rotation-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(name, 0o600)
        except OSError:
            pass
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


# ── the "key not accepted" state ─────────────────────────────────────────

def _default_dotenv():
    return os.environ.get("AEDELGARD_DOTENV") or None


def _is_stored_key(dotenv_path, key) -> bool:
    return bool(key) and key == kr.aedk_and_broker(dotenv_path, os.environ)[0]


def note_refused(dotenv_path=None, key: str | None = None) -> None:
    """The service refused the stored key at session mint. A refusal of some
    other key (a probe, a pasted candidate) says nothing about ours. Never raises."""
    try:
        dotenv_path = dotenv_path or _default_dotenv()
        if not dotenv_path or (key is not None and not _is_stored_key(dotenv_path, key)):
            return
        if not status(dotenv_path)["key_refused"]:
            _journal(dotenv_path, key_refused=True, refused_at=time.time())
    except Exception:  # noqa: BLE001 - bookkeeping must never fail a request
        log.debug("could not record the refused-key state", exc_info=True)


def note_accepted(dotenv_path=None, key: str | None = None) -> None:
    """The service accepted the stored key. Never raises."""
    try:
        dotenv_path = dotenv_path or _default_dotenv()
        if not dotenv_path or (key is not None and not _is_stored_key(dotenv_path, key)):
            return
        if status(dotenv_path)["key_refused"]:
            _journal(dotenv_path, key_refused=False, refused_at=None)
    except Exception:  # noqa: BLE001
        log.debug("could not clear the refused-key state", exc_info=True)


# ── where the key and the ring live ──────────────────────────────────────

def _ring_kind(dotenv_path) -> str:
    if lk.exists(dotenv_path):
        return "local"
    return "legacy"


def _load_ring(dotenv_path, key: str) -> dict:
    if _ring_kind(dotenv_path) == "local":
        return lk.load(dotenv_path)
    return kr.load(dotenv_path, key)


def _save_ring(dotenv_path, key: str, data: dict) -> None:
    if _ring_kind(dotenv_path) == "local":
        lk.save(dotenv_path, data)
    else:
        kr.save(dotenv_path, key, data)


def _secret_of(data: dict, name: str) -> str:
    rec = data.get(name)
    return (rec.get("secret") or "").strip() if isinstance(rec, dict) else ""


def _write_env_key(dotenv_path, key: str, previous: str | None = None) -> None:
    """Rewrite the key line in `.env` in place (and the transient previous-key
    line: set when `previous` is given, removed otherwise). Other lines stay."""
    p = Path(dotenv_path)
    out, seen = [], False
    for line in p.read_text(encoding="utf-8").splitlines():
        name = line.split("=", 1)[0].strip()
        if name == PREVIOUS_VAR:
            continue
        if name == KEY_VAR:
            if not seen:
                out.append(f"{KEY_VAR}={key}")
                if previous:
                    out.append(f"{PREVIOUS_VAR}={previous}")
            seen = True
            continue
        out.append(line)
    _atomic_write(p, "\n".join(out) + "\n")


def _promote(dotenv_path, new: str, old: str) -> None:
    """Make `new` the key in every place that already held one; retire `old`.
    Safe to repeat after a crash at any point."""
    in_file = bool(kr.env_get(dotenv_path, KEY_VAR))
    stamp = {"secret": old, "at": time.time()}
    if _ring_kind(dotenv_path) == "local":
        data = lk.load(dotenv_path)
        if old and old != new:
            data[RETIRED] = stamp
        rec = data.get("aedelgard")
        if isinstance(rec, dict) and rec.get("key"):
            rec["key"] = new
        lk.save(dotenv_path, data)
        if in_file:
            _write_env_key(dotenv_path, new)
        data.pop(PENDING, None)
        lk.save(dotenv_path, data)
    else:
        if in_file:
            _write_env_key(dotenv_path, new, previous=old)
        _reseal_legacy(dotenv_path, new, old)
        if in_file:
            _write_env_key(dotenv_path, new)
    os.environ[KEY_VAR] = new


def _reseal_legacy(dotenv_path, new: str, old: str) -> None:
    """Re-seal `keyring.enc` under `new`, carrying `old` as the retired key."""
    if not kr.keyring_path(dotenv_path).exists():
        data = {}
    else:
        try:
            data = kr.load(dotenv_path, new)      # a repeat: already re-sealed
        except ValueError:
            data = kr.load(dotenv_path, old)
    data.pop(PENDING, None)
    if old and old != new:
        data[RETIRED] = {"secret": old, "at": time.time()}
    kr.save(dotenv_path, new, data)


def _repair(dotenv_path) -> None:
    """Finish a legacy-ring promote that stopped between its two writes."""
    previous = kr.env_get(dotenv_path, PREVIOUS_VAR)
    if not previous:
        return
    new = kr.env_get(dotenv_path, KEY_VAR) or ""
    _reseal_legacy(dotenv_path, new, previous)
    _write_env_key(dotenv_path, new)
    os.environ[KEY_VAR] = new


# ── the service ──────────────────────────────────────────────────────────

def _fingerprint() -> str:
    from harness.providers import AedelgardProvider
    return AedelgardProvider._stable_fingerprint()


def _post(broker: str, path: str, key: str, **extra):
    """A device-made key is never sent: `dk.wire` swaps in its token."""
    import httpx
    return httpx.post(f"{broker.rstrip('/')}{path}", timeout=_TIMEOUT,
                      json={"registration_key": dk.wire(key),
                            "device_fingerprint": _fingerprint(), **extra})


def _accepted(broker: str, key: str) -> bool:
    """True/False as the service says; raises when it cannot be asked."""
    r = _post(broker, "/v1/sessions", key)
    if r.status_code == 200:
        return True
    if r.status_code in (401, 403):
        return False
    raise RuntimeError(f"the service answered HTTP {r.status_code}")


def _receipt(data_root, event: str, detail: dict) -> None:
    from harness.mind_sync import MindSyncClient
    MindSyncClient._write_receipt(Path(data_root), event, detail)


# ── regenerate ───────────────────────────────────────────────────────────

def regenerate(dotenv_path, data_root) -> dict:
    """New key from the service; the old one is turned off. See the module
    docstring and SPEC_key_regeneration.md 4.3. Returns state and times only."""
    _repair(dotenv_path)
    old, broker = kr.aedk_and_broker(dotenv_path, os.environ)
    _preflight(dotenv_path, old)
    new, generation = _rotate(dotenv_path, broker, old)
    try:
        data = _load_ring(dotenv_path, old)
        data[PENDING] = {"secret": new, "at": time.time()}
        _save_ring(dotenv_path, old, data)
        if _secret_of(_load_ring(dotenv_path, old), PENDING) != new:
            raise OSError("the pending key did not read back")
    except (OSError, ValueError) as e:
        raise RotationError("save", f"Could not store the new key: {e}") from e
    _journal(dotenv_path, state="pending", generation=generation,
             started_at=time.time(), old_key_off_at=None,
             keyring_uploaded=None, mind_uploaded=None)
    try:
        _confirm(broker, new)
    except KeyNotAccepted as e:
        raise RotationError("confirm", "The service refused the new key.") from e
    return _after_confirm(dotenv_path, data_root, new, old, broker, generation)


def _preflight(dotenv_path, old: str) -> None:
    """Local checks only. Whether the service accepts the current key is
    answered by the rotate call itself: a separate session mint here would
    spend one of the few the service allows per minute."""
    if status(dotenv_path)["state"] == "pending":
        raise RotationError("preflight", "A regeneration is already in progress.")
    if not old:
        raise RotationError("preflight", "No Aedelgard key is attached to this Body.")
    if not kr.env_get(dotenv_path, KEY_VAR) and not _ring_holds_key(dotenv_path):
        raise RotationError("preflight", "The key is supplied by the environment "
                            "only; this Body has nowhere to store a new one.")


def _ring_holds_key(dotenv_path) -> bool:
    if _ring_kind(dotenv_path) != "local":
        return False
    rec = lk.load(dotenv_path).get("aedelgard")
    return isinstance(rec, dict) and bool(rec.get("key"))


def _rotate(dotenv_path, broker: str, old: str) -> tuple[str, int]:
    """The new key is made HERE and the service is told only its token, so
    the backup sealed under it is one the service cannot open. A service that
    predates device-made keys ignores the token and mints a key itself; that
    key is adopted as before (the backup then stays one the service could
    open, and the key page says so).

    A token can lose a registration race (HTTP 409): it is then spent, so the
    whole device key is minted afresh and the rotate call retried with the new
    token. Only a fresh key gets a fresh token; a refused one is never reused."""
    for _attempt in range(ROTATE_ATTEMPTS):
        device = dk.mint()
        try:
            r = _post(broker, "/v1/key/rotate", old,
                      new_registration_key=dk.service_token(device))
        except Exception as e:  # noqa: BLE001 - any transport failure is "cannot reach"
            raise RotationError("rotate", f"The service cannot be reached: {e}. "
                                "Nothing was changed.") from e
        if r.status_code in (401, 403):
            note_refused(dotenv_path)
            raise RotationError("preflight", "The service does not accept the current key.")
        if r.status_code == 409:
            # A collision, not a refusal of the Body: mint a new key and retry.
            continue
        try:
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}")
            body = r.json()
            if body.get("supplied") is True:
                return device, int(body.get("generation") or 0)
            new = (body.get("registration_key") or "").strip()
            if not new.startswith("aedk_") or kr.secret_defect(new):
                raise RuntimeError("the service returned no usable key")
            return new, int(body.get("generation") or 0)
        except Exception as e:  # noqa: BLE001
            raise RotationError("rotate", "The service did not issue a new key "
                                f"({e}). Nothing was changed.") from e
    raise RotationError("rotate", "The service would not register a device-made key "
                        f"after {ROTATE_ATTEMPTS} attempts (HTTP 409). "
                        "Nothing was changed.")


def _confirm(broker: str, new: str) -> dict:
    try:
        r = _post(broker, "/v1/key/rotate/confirm", new)
    except Exception as e:  # noqa: BLE001
        raise RotationError("confirm", f"The service cannot be reached: {e}") from e
    if r.status_code in (401, 403):
        raise KeyNotAccepted("the pending key is no longer accepted")
    if r.status_code != 200:
        raise RotationError("confirm", f"The service answered HTTP {r.status_code}.")
    return r.json()


def _after_confirm(dotenv_path, data_root, new, old, broker, generation) -> dict:
    _promote(dotenv_path, new, old)
    off_at = time.time()
    _journal(dotenv_path, state="confirmed", generation=generation,
             old_key_off_at=off_at, key_refused=False, refused_at=None)
    _receipt(data_root, "key_regenerated",
             {"generation": generation, "old_key_off_at": off_at})
    uploaded = _upload_keyring(dotenv_path, new, broker)
    _journal(dotenv_path, keyring_uploaded=uploaded)
    return {"status": "rotated", "generation": generation,
            "old_key_off_at": off_at, "keyring_uploaded": uploaded,
            "private": dk.is_device_key(new)}


def _upload_keyring(dotenv_path, key: str, broker: str):
    """True/False for a Body with a key-sealed ring; None when it has none."""
    if not kr.keyring_path(dotenv_path).exists():
        return None
    try:
        kr.KeyringSyncClient(broker_url=broker, aedk=key).push(dotenv_path)
        return True
    except Exception as e:  # noqa: BLE001 - recorded, retried by finish_backup
        log.warning("keyring upload after regeneration failed: %s", str(e)[:160])
        return False


# ── finish_backup / resume ───────────────────────────────────────────────

def finish_backup(dotenv_path, data_root) -> dict:
    """Upload the mind (and a keyring still owed) under the new key; when both
    are settled, drop the retired key."""
    st = status(dotenv_path)
    if st["state"] != "confirmed":
        return {"mind_uploaded": bool(st["mind_uploaded"]),
                "keyring_uploaded": st["keyring_uploaded"], "reason": "nothing owed"}
    key, broker = kr.aedk_and_broker(dotenv_path, os.environ)
    keyring = st["keyring_uploaded"]
    if keyring is False:
        keyring = _upload_keyring(dotenv_path, key, broker)
    mind, reason = _upload_mind(data_root, key, broker, st["generation"])
    _journal(dotenv_path, keyring_uploaded=keyring, mind_uploaded=mind)
    if mind and keyring in (True, None):
        data = _load_ring(dotenv_path, key)
        if data.pop(RETIRED, None) is not None:
            _save_ring(dotenv_path, key, data)
        _journal(dotenv_path, state="done")
    return {"mind_uploaded": mind, "keyring_uploaded": keyring, "reason": reason}


def _upload_mind(data_root, key: str, broker: str, generation) -> tuple[bool, str]:
    from harness.mind_sync import MindSyncClient
    try:
        client = MindSyncClient(broker_url=broker, aedk=key)
        try:
            client.push(Path(data_root))
            return True, ""
        except Exception as e:  # noqa: BLE001 - reported, never forced
            reason = str(e)[:240]
            # Another machine with the new key may already have re-sealed it.
            meta = client.meta()
            if meta.get("exists") and generation and \
                    int(meta.get("key_generation") or 0) >= int(generation):
                return True, "the backup was already sealed under the new key"
            return False, reason
    except Exception as e:  # noqa: BLE001
        return False, str(e)[:240]


def resume(dotenv_path, data_root) -> dict:
    """Pick up a regeneration that was interrupted. Called at start."""
    _repair(dotenv_path)
    st = status(dotenv_path)
    if st["state"] == "confirmed":
        return {"action": "uploads_resumed", **finish_backup(dotenv_path, data_root)}
    if st["state"] != "pending":
        return {"action": "none"}
    old, broker = kr.aedk_and_broker(dotenv_path, os.environ)
    try:
        data = _load_ring(dotenv_path, old)
    except (OSError, ValueError):
        return {"action": "waiting"}
    new = _secret_of(data, PENDING)
    if not new:
        # No pending key left: the promote already ran, or nothing was stored.
        _journal(dotenv_path, state="confirmed" if _secret_of(data, RETIRED) else "idle")
        return resume(dotenv_path, data_root) if _secret_of(data, RETIRED) else {"action": "none"}
    try:
        reply = _confirm(broker, new)
    except KeyNotAccepted:
        data.pop(PENDING, None)
        _save_ring(dotenv_path, old, data)
        _journal(dotenv_path, state="idle")
        return {"action": "discarded"}
    except RotationError:
        return {"action": "waiting"}
    generation = int(reply.get("generation") or st["generation"] or 0)
    _after_confirm(dotenv_path, data_root, new, old, broker, generation)
    return {"action": "confirmed"}


# ── replace ──────────────────────────────────────────────────────────────

def replace(dotenv_path, data_root, new_key: str) -> dict:
    """Adopt a key regenerated elsewhere. Moves no memory."""
    _repair(dotenv_path)
    new_key = (new_key or "").strip().strip("'\"")
    if not new_key.startswith(("aedk_", dk.DEVICE_PREFIX, "grk_")) or kr.secret_defect(new_key):
        raise KeyNotAccepted("That is not an Aedelgard key.")
    old, broker = kr.aedk_and_broker(dotenv_path, os.environ)
    if not old:
        raise RotationError("preflight", "No Aedelgard key is attached to this "
                            "Body. Connect one from the Backup page.")
    try:
        ok = _accepted(broker, new_key)
    except Exception as e:  # noqa: BLE001 - silence is not acceptance
        raise RotationError("preflight", f"The service cannot be reached: {e}") from e
    if not ok:
        raise KeyNotAccepted("The service does not accept that key.")
    same = _same_mind(data_root, new_key, broker)
    if new_key != old:
        _promote(dotenv_path, new_key, old)
        _receipt(data_root, "key_replaced", {"same_mind": same})
    note_accepted(dotenv_path)
    return {"status": "replaced", "same_mind": same}


def _same_mind(data_root, key: str, broker: str):
    """True when the backup behind `key` is this machine's mind, None when the
    backup is empty; raises DifferentMind otherwise."""
    from harness.mind_sync import MindSyncClient
    try:
        meta = MindSyncClient(broker_url=broker, aedk=key).meta()
    except Exception as e:  # noqa: BLE001
        raise RotationError("preflight", f"The backup could not be read: {e}") from e
    if not meta.get("exists"):
        return None
    try:
        local = (Path(data_root) / "config" / "mind_id").read_text(encoding="utf-8").strip()
    except OSError:
        local = ""
    if not local or meta.get("mind_id") != local:
        raise DifferentMind("That key belongs to the backup of a different mind.")
    return True
