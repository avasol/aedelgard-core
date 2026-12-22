"""CHANNEL MIGRATION — moving a channel token out of the environment and into
the ring, and binding the one existing owner (SPEC_channels.md §8/§8.1, C3b).

Stdlib + harness only. The process environment is never read for a token: the
body's ``.env`` FILE is the only source, because that is what the next process
will boot from. A channel token can only ever come from the ring.

Never logs a token.
"""
from __future__ import annotations

import collections.abc
import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from harness import keyring
from harness import local_keyring

log = logging.getLogger("aedelgard.channels")

# Process variables that could carry a channel token from outside.
CHANNEL_ENV = ("DISCORD_BOT_TOKEN", "AEDELGARD_KEY_DISCORD")

DISCORD_EXT = "aedelgard-discord"
_OWNER_VAR = "DISCORD_AUTHORIZED_USER_ID"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write_text(path: Path, text: str) -> None:
    """Rewrite ``path`` atomically: temp file in the same dir, then os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".env-", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _is_token_line(line: str) -> bool:
    return line.split("=", 1)[0].strip() == "DISCORD_BOT_TOKEN"


def env_file_token(dotenv_path):
    """The ``DISCORD_BOT_TOKEN`` value from the body's ``.env`` FILE, or None.

    The process environment is never read for a token.
    """
    return keyring.env_get(dotenv_path, "DISCORD_BOT_TOKEN")


def strip_env_token(dotenv_path) -> bool:
    """Remove every ``DISCORD_BOT_TOKEN=`` line from the file, keeping every
    other line and its order. Missing file is a no-op. True when a line went."""
    p = Path(dotenv_path)
    try:
        text = p.read_text(encoding="utf-8")
    except OSError:
        return False
    lines = text.splitlines(keepends=True)
    kept = [line for line in lines if not _is_token_line(line)]
    if len(kept) == len(lines):
        return False
    _atomic_write_text(p, "".join(kept))
    return True


def move_token(dotenv_path, ring) -> bool:
    """When ``ring`` has no ``discord`` key and the file has a token, set it.

    Pure on ``ring``. True when the ring was changed.
    """
    if not isinstance(ring, dict) or "discord" in ring:
        return False
    token = env_file_token(dotenv_path)
    if not token:
        return False
    ring["discord"] = {"key": token}
    return True


def migrate_token(dotenv_path, aedk: str = "") -> str:
    """Move the file's token into the ring that exists, then strip the file.

    Returns ``"moved"``, ``"kept"`` (ring already had one; the file line is
    stripped anyway), ``"none"`` (no token in the file), ``"no_ring"`` (token in
    the file but no ring to hold it; the file is left alone) or ``"error"``.
    Never raises; on error the file is untouched.
    """
    try:
        token = env_file_token(dotenv_path)
        if not token:
            return "none"
        if local_keyring.exists(dotenv_path):
            ring = local_keyring.load(dotenv_path)

            def _save(data):
                local_keyring.save(dotenv_path, data)
        elif aedk:
            ring = keyring.load(dotenv_path, aedk)

            def _save(data):
                keyring.save(dotenv_path, aedk, data)
        else:
            log.warning("channel token found in .env but no keyring to hold it; "
                        "leaving the file alone")
            return "no_ring"
        moved = move_token(dotenv_path, ring)
        _save(ring)          # save the ring BEFORE stripping the file
        strip_env_token(dotenv_path)
        return "moved" if moved else "kept"
    except Exception as exc:
        log.warning("channel token migration failed: %s", exc)
        return "error"


def pop_inherited(environ) -> None:
    """Remove every ``CHANNEL_ENV`` name from ``environ``."""
    if not isinstance(environ, collections.abc.MutableMapping):
        return
    for name in CHANNEL_ENV:
        environ.pop(name, None)


def _marker_present(marker: Path) -> bool:
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and DISCORD_EXT in data


def _write_marker(marker: Path) -> None:
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data[DISCORD_EXT] = _now_iso()
    marker.parent.mkdir(parents=True, exist_ok=True)
    tmp = marker.with_name(marker.name + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, marker)


def migrate_owner(data_root, dotenv_path, environ) -> bool:
    """Bind the one existing Discord owner id, once per mind. Never raises.

    The id is ``DISCORD_AUTHORIZED_USER_ID`` from the ``.env`` file, else from
    ``environ`` (it is not a secret). Returns True when it bound someone.
    """
    try:
        root = Path(data_root)
        marker = root / "channels" / "migrated.json"
        if _marker_present(marker):
            return False
        owner_id = keyring.env_get(dotenv_path, _OWNER_VAR)
        if not owner_id and isinstance(environ, collections.abc.Mapping):
            owner_id = environ.get(_OWNER_VAR)
        if not isinstance(owner_id, str) or not owner_id.isdigit():
            return False
        from harness.channel_owners import Owners
        owners = Owners(root)
        if owners.bound(DISCORD_EXT):
            _write_marker(marker)
            return False
        conv = f"dm:{owner_id}"
        owners.bind(DISCORD_EXT, owner_id, conv=conv)
        if owners.default_place() is None:
            owners.set_default_place(DISCORD_EXT, conv)
        _write_marker(marker)
        return True
    except Exception as exc:
        log.warning("owner migration failed: %s", exc)
        return False


def journal_key(ext, conv):
    """``conv`` unchanged for the Discord extension (history continues under the
    old bare channel id), else ``f"{ext}:{conv}"``."""
    if ext == DISCORD_EXT:
        return conv
    return f"{ext}:{conv}"


# ── the unified owner DM (one thread on every surface) ──────────────────────
#
# A paired Discord DM and the in-app Tower chat are ONE conversation: the
# operator speaks to the same mind in both, so the DM's history, its pills and
# its turns belong to 'tower'. A guild room (a different conv of the same
# extension) stays a separate thread, and every other extension keeps its own
# ``ext:conv`` key. These helpers are the one place that decides this.

OWNER_CHANNEL = "tower"


def owner_convs(owners, ext=DISCORD_EXT) -> set:
    """The non-empty conversations of ``ext`` that belong to the owner.

    The bound conversation (``owners.conv_for``), every bound row that carries a
    ``conv``, and the DM-shaped ``dm:<sender>`` alias of those rows only. An
    unbound ``owners.bind(EXT, "42")`` therefore names NOTHING: a sender alone is
    not a conversation. Never raises; a missing/odd ``owners`` is an empty set.
    """
    out: set = set()
    if owners is None:
        return out
    try:
        conv = owners.conv_for(ext)
    except Exception:
        conv = None
    if conv:
        out.add(str(conv))
    try:
        rows = owners.bound(ext) or []
    except Exception:
        rows = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("conv"):
            continue
        out.add(str(row.get("conv")))
        sender = row.get("sender")
        if sender is not None:
            out.add(f"dm:{sender}")
    return out


def is_owner_dm(ext, conv, owners) -> bool:
    """True iff ``conv`` is the owner's Discord DM, i.e. the Tower thread.

    Only Discord unifies (its bound conv IS the operator's DM); any other
    extension, a missing ``owners`` and an empty ``conv`` are never the DM.
    """
    if ext != DISCORD_EXT or owners is None or not conv:
        return False
    try:
        return str(conv) in owner_convs(owners, DISCORD_EXT)
    except Exception:
        return False


def owner_journal_key(ext, conv, owners=None) -> str:
    """The journal/conversation key for an inbound turn.

    'tower' for the unified owner DM, else the unchanged :func:`journal_key`
    (so a guild room and every other extension keep their own history).
    """
    if is_owner_dm(ext, conv, owners):
        return OWNER_CHANNEL
    return journal_key(ext, conv)


def owner_channel_aliases(data_root) -> set:
    """Every journal channel name that belongs to the unified owner thread.

    Always contains 'tower'; adds the bound Discord DM conversations. Read from
    the mind's ``channels/owners.json`` under ``data_root``. Never raises.
    """
    aliases = {OWNER_CHANNEL}
    try:
        from .channel_owners import Owners
        aliases |= owner_convs(Owners(data_root), DISCORD_EXT)
    except Exception as exc:  # a broken/unreadable mind root is just 'tower'
        log.debug("owner aliases unavailable for %r: %s", data_root, exc)
    return aliases
