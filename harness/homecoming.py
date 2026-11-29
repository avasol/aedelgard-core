"""THE HOMECOMING, VISIBLE: the first-key-in mind download as a background job.

Setup used to pull the whole sealed mind (hundreds of MB) inside the /api/setup
request. The page sat on "Ready" with no sign of life for minutes, and a slow
line looked exactly like a hang. Now setup starts this job and returns at once;
the page polls `status()` and draws a bar with bytes, rate and an estimate, and
relaunches only when the job reports `done`.

One job per process. State is in memory only (a relaunch ends it by design: the
restore is on disk by then). Never raises out of the thread: a failure becomes
`phase="error"` with a plain message, and the body starts without the mind
rather than half-restored (restore_mind_zip runs only after a full, authenticated
unseal).
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

_LOCK = threading.Lock()
_STATE: dict = {"phase": "idle"}

PHASES = ("idle", "connecting", "downloading", "unsealing", "restoring",
          "done", "error", "skipped")

# A conflict found at setup is held here (memory only, never on disk) so the
# setup page can ask the human and then adopt with the same client. A
# relaunch forgets it, which is right: the choice belongs to that moment.
_HELD: dict = {}


def decide(client, root) -> dict:
    """What should a body do with the vault it just met? (2026-10-02)

    - "fresh":    the vault is empty; this body founds the lineage.
    - "same":     this body already IS the vault's mind (same lineage id).
    - "adopt":    the vault holds a mind and no human has spoken to this body
                  yet. Bring the mind home, even if a first launch has already
                  written index files (the old "palace/ is empty" test skipped
                  the homecoming in silence for exactly that reason).
    - "conflict": the vault holds a mind AND this body has its own memories.
                  Never decided silently: the human chooses. Backup is turned
                  off here so the two minds cannot fight over the one copy.
    - "none":     the vault could not be reached; setup carries on honestly.
    """
    from harness import mind_sync as _ms
    root = Path(root)
    try:
        meta = client.meta()
    except Exception as e:  # noqa: BLE001 - offline setup still awakens
        return {"action": "none", "reason": str(e)[:200]}
    if not meta.get("exists"):
        return {"action": "fresh"}
    local_id = ""
    try:
        local_id = (root / "config" / "mind_id").read_text(encoding="utf-8").strip()
    except OSError:
        pass
    if local_id and meta.get("mind_id") == local_id:
        return {"action": "same"}
    if _ms.never_spoken_to(root):
        return {"action": "adopt"}
    _ms.set_continuous(root, False)
    fp = _ms.local_mind_footprint(root)
    return {"action": "conflict",
            "vault": {"updated_at": meta.get("updated_at") or meta.get("uploaded_at"),
                      "size": meta.get("size")},
            "local": fp}


def hold(client, root) -> None:
    with _LOCK:
        _HELD.clear()
        _HELD.update(client=client, root=str(root))


def held():
    with _LOCK:
        return (_HELD.get("client"), _HELD.get("root"))


def _set(**kw) -> None:
    with _LOCK:
        _STATE.update(kw)
        _STATE["updated_at"] = time.time()


def status() -> dict:
    """A snapshot for the setup page. Adds rate (bytes/s) and eta (s) while
    downloading; both are estimates from the average so far."""
    with _LOCK:
        s = dict(_STATE)
    if s.get("phase") == "downloading":
        done = s.get("bytes_done") or 0
        total = s.get("bytes_total") or 0
        elapsed = max(0.001, time.time() - (s.get("download_started") or time.time()))
        rate = done / elapsed if done else 0.0
        s["rate"] = rate
        s["eta"] = ((total - done) / rate) if (rate > 0 and total > done) else None
    return s


def running() -> bool:
    with _LOCK:
        return _STATE.get("phase") in ("connecting", "downloading", "unsealing", "restoring")


def reset() -> None:
    """Tests only."""
    with _LOCK:
        _STATE.clear()
        _STATE["phase"] = "idle"


def _progress(phase: str, done: int = 0, total: int = 0) -> None:
    if phase == "downloading":
        with _LOCK:
            if _STATE.get("phase") != "downloading":
                _STATE["download_started"] = time.time()
            _STATE.update(phase="downloading", bytes_done=done, bytes_total=total,
                          updated_at=time.time())
    else:
        _set(phase=phase)


def _wait_for_first_seed() -> None:
    """Let a first-run seed finish before the vault is touched, if a launcher
    is already loaded. Never imports the launcher and never raises."""
    try:
        mod = sys.modules.get("body_launch") or sys.modules.get("packaging.common.body_launch")
        wait = getattr(mod, "wait_for_deferred_seed", None)
        if callable(wait):
            wait()
    except Exception:  # noqa: BLE001 - the homecoming must carry on regardless
        pass


def _run(client, root: Path) -> None:
    try:
        _set(phase="connecting")
        _wait_for_first_seed()
        if not client.meta().get("exists"):
            _set(phase="skipped", message="The vault is empty: this body starts fresh.")
            return
        # One writer per cloud copy is the design (docs/MANY_BODIES.md), but
        # until per-body copies exist an adopted mind must not start pushing:
        # a sibling body is likely still alive and the two would overwrite the
        # one snapshot in turn. Same rule as /api/sync/pull. The Tower toggle
        # turns it back on deliberately.
        from harness import mind_sync as _ms
        _ms.set_continuous(root, False)
        if _ms.local_mind_footprint(root)["files"]:
            # This body already holds files (a first launch's index, or the
            # human chose to replace its own memories). Never overwrite open
            # databases from a live process: download, verify, and queue an
            # exact replacement that main.py applies before the agent starts,
            # with a rescue copy of the current files written first.
            from harness import pending_restore as _pr
            blob = client._download_sealed(_progress)
            if blob is None:
                _set(phase="skipped", message="The vault is empty: this body starts fresh.")
                return
            _set(phase="unsealing")
            plain = _exact_restore_plain(client.aedk, blob)
            if plain is None:
                # An older vault without a complete manifest cannot be applied
                # as an exact replacement (main.py would refuse to boot on
                # it). Fall back to the old overlay restore, rescue first.
                _set(phase="restoring")
                out = client.pull_from_blob(root, blob)
                _set(phase="done", restored_files=out.get("restored_files", 0))
                return
            _pr.stage(root, client.aedk, blob, plain=plain)
            del plain
            import hashlib as _hl
            client._write_receipt(root, "adopt", {"staged": True, "sealed_bytes": len(blob),
                                                  "vault_sha256": _hl.sha256(blob).hexdigest()})
            _set(phase="done", staged=True, restored_files=0,
                 message="Your mind is downloaded and checked. It takes its place when Aedelgard restarts.")
            return
        out = client.pull(root, progress=_progress)
        _set(phase="done", restored_files=out.get("restored_files", 0))
    except Exception as e:  # noqa: BLE001 - the page must hear every failure
        _set(phase="error", message=f"The mind could not come home: {e}")


def _exact_restore_plain(aedk, blob):
    """Unseal ONCE and run THE exact-restore contract (the same function the
    boot-time apply runs, so a snapshot cannot pass here and fail there:
    Galadriel's R1, 2026-10-02). Returns the plaintext if it would apply,
    None if not (the caller then falls back to the overlay restore)."""
    from harness import pending_restore as _pr
    try:
        plain = _pr.validate(aedk, blob)
        _pr.exact_contract(plain)
        return plain
    except _pr.ContractError:
        return None


def start(client, root) -> bool:
    """Start the homecoming once. Returns False if one is already running."""
    with _LOCK:
        if _STATE.get("phase") in ("connecting", "downloading", "unsealing", "restoring"):
            return False
        _STATE.clear()
        _STATE.update(phase="connecting", started_at=time.time(), updated_at=time.time())
    t = threading.Thread(target=_run, args=(client, Path(root)),
                         name="homecoming", daemon=True)
    t.start()
    return True
