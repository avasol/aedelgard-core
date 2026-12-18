"""HASH-PINNED SANCTIFIED RECIPES (Rung 3) — SPEC_sanctified_recipes.md.

An operator pins the exact SHA-256 of a local ``commands/<name>.json`` recipe
into an HMAC-sealed, operator-only trust store, so an intact run flows at
``yellow`` (audited, zero cards) while any 1-byte edit, tamper attempt, or
metacharacter injection fails closed back to ``red``.

The seal is keyed from the device-local keyring secret:

    HMAC-SHA256(local_keyring._secret(data_root), b"aedelgard:sanctified-recipes:v1")

Reads derive the key with ``create=False`` (a missing key fails closed);
``sanctify`` derives it with ``create=True`` (the operator is sealing).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("aedelgard.sanctified")

STORE_FILENAME = "sanctified_recipes.json"
SHELL_META_RE = re.compile(r"[;&|`$()<>\\'\"\r\n]")

_HMAC_CONTEXT = b"aedelgard:sanctified-recipes:v1"
STORE_VERSION = 1
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,39}$")


class StoreError(Exception):
    """The trust store exists but cannot be trusted (unreadable or corrupt)."""


def _valid_name(name) -> bool:
    return isinstance(name, str) and bool(NAME_RE.match(name))


def store_path(data_root) -> Path:
    """``<data_root>/sanctified_recipes.json`` — the operator-only trust store."""
    return Path(data_root) / STORE_FILENAME


# ── the seal key ────────────────────────────────────────────────────────

def _signing_key(data_root, *, create: bool) -> bytes:
    """Derive the per-body sealing key from the local keyring secret.

    ``create=False`` on every read: a missing keyring secret raises, so a body
    that has lost its key can never accept a seal it did not mint.
    """
    from harness.local_keyring import _secret
    secret = _secret(Path(data_root), create=create)
    return hmac.new(secret.encode("utf-8"), _HMAC_CONTEXT, hashlib.sha256).digest()


def _entry_mac(key: bytes, name: str, sha256: str, expires_at) -> str:
    """The per-entry MAC over ``f'{name}\\n{sha256}\\n{expires_at or ""}'``."""
    body = f"{name}\n{sha256}\n{expires_at or ''}".encode("utf-8")
    return hmac.new(key, body, hashlib.sha256).hexdigest()


# ── the recipe's own bytes ──────────────────────────────────────────────

def recipe_sha256(commands_dir, name: str) -> str:
    """The SHA-256 of one local recipe file's exact bytes."""
    if not _valid_name(name):
        raise ValueError(f"invalid recipe name: {name!r}")
    path = Path(commands_dir) / f"{name}.json"
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def args_safe_for_sanctification(resolved_args) -> tuple[bool, str]:
    """True only when no resolved argument can smuggle a shell construct.

    Sanctification trusts the RECIPE's bytes, never the caller's arguments, so
    even a recipe that declares an over-permissive pattern cannot be used to
    bypass the red gate.
    """
    if not resolved_args:
        return True, "ok"
    if not isinstance(resolved_args, dict):
        return False, "bad_args"
    for key, value in resolved_args.items():
        if not isinstance(value, str):
            return False, f"arg {key} is not a string"
        if SHELL_META_RE.search(value):
            return False, f"arg {key} has shell metacharacters"
    return True, "ok"


# ── the run plumbing ────────────────────────────────────────────────────

async def run_local_recipe(memory_dir, ledger_dir, name, args, *, run_step, ask,
                           adjudicate, ledger_name=None, commands_dir=None) -> str:
    """Run one LOCAL ``commands/<name>.json`` recipe through the red gate.

    Local recipes are the only ones whose exact bytes may be sanctified
    (SPEC_sanctified_recipes.md §2.5), so this is the one call that hands the
    body's ``data_root`` down to ``reflex_arc.run_recipe`` — an extension recipe
    (``ext.command``) is never sanctified and must not pass one.

    ``commands_dir`` lets the caller pass the already-resolved recipe directory
    (the agent reads it once in the run_command branch); ``data_root`` still
    comes from ``memory_dir``, never from that path.
    """
    from harness import reflex_arc
    root = Path(memory_dir)
    cdir = Path(commands_dir) if commands_dir is not None else reflex_arc.commands_dir(root)
    return await reflex_arc.run_recipe(
        cdir, ledger_dir, name, args,
        run_step=run_step, ask=ask, os_key=reflex_arc.os_key(),
        adjudicate=adjudicate, ledger_name=ledger_name,
        data_root=root.parent,
    )


def approval_card(reason=None, source=None, card=None) -> dict:
    """The asking card's metadata: the gate's reason/source plus any recipe pin.

    A recipe card's ``command`` never overwrites the gate's own command, and a
    ``None``/``False`` value never lands as metadata.
    """
    out = {k: v for k, v in (("reason", reason), ("source", source)) if v}
    if isinstance(card, dict):
        out.update({k: v for k, v in card.items() if k != "command"})
    return out


# ── the trust store on disk ─────────────────────────────────────────────

def _read_store(data_root) -> dict:
    path = store_path(data_root)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"version": STORE_VERSION, "entries": {}}
    except OSError as e:
        raise StoreError(f"unreadable trust store: {e}")
    try:
        doc = json.loads(raw)
    except ValueError as e:
        raise StoreError(f"corrupt trust store: {e}")
    if not isinstance(doc, dict):
        raise StoreError("corrupt trust store: not an object")
    entries = doc.get("entries")
    if entries is None:
        doc["entries"] = {}
    elif not isinstance(entries, dict):
        raise StoreError("corrupt trust store: entries is not an object")
    doc.setdefault("version", STORE_VERSION)
    return doc


def _write_store(data_root, doc: dict) -> None:
    """Atomic 0600 write: a half-written store must never be a readable one."""
    root = Path(data_root)
    root.mkdir(parents=True, exist_ok=True)
    target = store_path(root)
    fd, tmp = tempfile.mkstemp(prefix=".sanctified-", dir=str(root))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


# ── the operator's verbs ────────────────────────────────────────────────

def sanctify(data_root, commands_dir, name: str, *, expires_at: str | None = None,
             surface: str = "tower") -> dict:
    """Pin one recipe's exact bytes into the sealed trust store. Returns the entry."""
    if not _valid_name(name):
        raise ValueError(f"invalid recipe name: {name!r}")
    sha = recipe_sha256(commands_dir, name)      # missing file raises: nothing to pin
    key = _signing_key(Path(data_root), create=True)
    try:
        doc = _read_store(data_root)
    except StoreError as e:
        # A tampered store is dead weight; sealing over it drops no valid seal
        # silently (every read fails closed on it anyway) and starts clean.
        log.warning("starting a fresh trust store: %s", e)
        doc = {"version": STORE_VERSION, "entries": {}}
    entry = {
        "name": name,
        "sha256": sha,
        "sanctified_at": datetime.now(timezone.utc).isoformat(),
        "expires_at": expires_at,
        "surface": surface,
        "mac": _entry_mac(key, name, sha, expires_at),
    }
    doc["entries"][name] = entry
    doc["version"] = doc.get("version") or STORE_VERSION
    _write_store(data_root, doc)
    return dict(entry)


def revoke(data_root, name: str) -> bool:
    """Remove one seal. True when a seal was actually there to remove."""
    if not _valid_name(name):
        return False
    try:
        doc = _read_store(data_root)
    except StoreError as e:
        log.warning("cannot revoke %s: %s", name, e)
        return False
    if name not in doc["entries"]:
        return False
    doc["entries"].pop(name, None)
    _write_store(data_root, doc)
    return True


# ── the reads (every path fails closed) ─────────────────────────────────

def _expired(expires_at, now: datetime) -> bool:
    if not expires_at:
        return False
    try:
        when = datetime.fromisoformat(str(expires_at))
    except (ValueError, TypeError):
        return True                       # unparseable expiry is a dead seal
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when <= now


def _check(data_root, commands_dir, name: str,
           now: datetime) -> tuple[bool, str]:
    """(intact, reason) for one recipe. The full fail-closed ladder."""
    if not _valid_name(name):
        return False, "bad_name"
    try:
        key = _signing_key(Path(data_root), create=False)
    except Exception:
        return False, "missing_key"
    try:
        doc = _read_store(data_root)
    except StoreError:
        return False, "corrupt_store"
    entry = doc["entries"].get(name)
    if not isinstance(entry, dict):
        return False, "not_sanctified"
    sha = entry.get("sha256")
    expires_at = entry.get("expires_at")
    mac = entry.get("mac")
    if not isinstance(sha, str) or not isinstance(mac, str):
        return False, "bad_mac"
    expected = _entry_mac(key, name, sha, expires_at)
    try:
        if not hmac.compare_digest(mac.encode("utf-8"),
                                   expected.encode("utf-8")):
            return False, "bad_mac"
    except Exception:
        return False, "bad_mac"
    if _expired(expires_at, now):
        return False, "expired"
    try:
        live = recipe_sha256(commands_dir, name)
    except FileNotFoundError:
        return False, "missing_recipe"
    except (OSError, ValueError):
        return False, "unreadable_recipe"
    if live != sha:
        return False, "hash_mismatch"
    return True, "ok"


def is_sanctified(data_root, commands_dir, name: str, *,
                  now: datetime | None = None) -> tuple[bool, str]:
    """True only for an intact, unexpired, HMAC-verified, hash-matching seal."""
    try:
        return _check(data_root, commands_dir, name,
                      now or datetime.now(timezone.utc))
    except Exception as e:                    # any plumbing failure fails closed
        log.debug("sanctification check failed for %s: %s", name, e)
        return False, "error"


def list_sanctified(data_root, commands_dir, *,
                    now: datetime | None = None) -> list[dict]:
    """Every stored seal with its live verdict: [{name, sha256, intact, ...}]."""
    when = now or datetime.now(timezone.utc)
    try:
        doc = _read_store(data_root)
    except StoreError:
        return []
    rows = []
    for name, entry in sorted(doc["entries"].items()):
        entry = entry if isinstance(entry, dict) else {}
        ok, reason = is_sanctified(data_root, commands_dir, name, now=when)
        rows.append({
            "name": name,
            "sha256": str(entry.get("sha256") or ""),
            "sanctified_at": entry.get("sanctified_at"),
            "expires_at": entry.get("expires_at"),
            "surface": entry.get("surface"),
            "intact": ok,
            "reason": reason,
        })
    return rows
