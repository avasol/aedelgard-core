"""BODY IDENTITY (SPEC_extensions.md §12.1) — many bodies, one mind.

Every body has a ``body.json`` at its data root naming *which* body this is
(``body_id``), what it is called, its OS, and a machine fingerprint used only
to detect a copied data folder (a copy on another machine mints a new
``body_id``). ``body.json`` never rides the mind.

The mind keeps a register of its bodies, ``bodies.json`` at the data root,
which *does* ride: ``{body_id: {name, os, first_seen, last_seen}}``. Each body
upserts itself at boot at day granularity, so it does not wake the backup on
every boot.

Stdlib only. ``machine_fingerprint`` is always called through the module
attribute so tests can monkeypatch it.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import tempfile
import uuid
from datetime import date, datetime
from pathlib import Path

BODY_FILE = "body.json"
BODIES_FILE = "bodies.json"

_NAME_MAX = 40


def os_name(system: str | None = None) -> str:
    """Map a ``platform.system()`` value to our three-body vocabulary."""
    if system is None:
        system = platform.system()
    if system == "Windows":
        return "windows"
    if system == "Darwin":
        return "macos"
    return "linux"


def machine_fingerprint() -> str:
    """A hash of host facts, used only to detect a copied data folder.

    ``uuid.getnode()`` returns a RANDOM value (multicast bit set) when no
    hardware address is found, different in every process. Folding that into
    the fingerprint would make every boot look like a copied folder, so it is
    left out when it is random; only ``platform.node()`` and
    ``platform.system()`` are used then.
    """
    node = uuid.getnode()
    if (node >> 40) & 1:
        raw = f"{platform.node()}|{platform.system()}"
    else:
        raw = f"{platform.node()}|{node}|{platform.system()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _write_json_atomic(path: Path, data) -> None:
    """Write JSON via a temp file in the same dir, then ``os.replace``."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_json(path: Path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None


def _new_body() -> dict:
    name = (platform.node() or "body")[:_NAME_MAX]
    return {
        "body_id": uuid.uuid4().hex,
        "name": name,
        "os": os_name(),
        "machine": machine_fingerprint(),
        "host": platform.node(),
        "created_at": datetime.now().isoformat(),
    }


def body_info(data_root) -> dict:
    """Return this body's identity, minting a new one when needed.

    A missing/unreadable ``body.json`` — or one whose ``machine`` differs from
    this machine (a copied folder) or whose ``root`` differs from this data
    folder (a copy on the same machine) — mints a fresh body. A ``body.json``
    written before ``root`` existed has no ``root`` field: it is adopted (the
    current root is written in, the ``body_id`` kept) so existing bodies keep
    their identity on upgrade. The ``os`` field is always refreshed to the
    current OS when it differs.
    """
    data_root = Path(data_root)
    root = str(data_root.resolve())
    path = data_root / BODY_FILE
    info = _read_json(path)
    if isinstance(info, dict) and info.get("machine") != machine_fingerprint() \
            and _same_host(info, root):
        # The fingerprint folds in a MAC address, and Windows hands back a
        # different adapter's after a dock, VPN or update. Same host name, OS
        # and folder is this machine: keep the body instead of minting a new
        # one each time (one machine had registered itself 36 times).
        info["machine"] = machine_fingerprint()
        info["host"] = platform.node()
        _write_json_atomic(path, info)
    if not isinstance(info, dict) or info.get("machine") != machine_fingerprint() \
            or ("root" in info and info.get("root") != root):
        info = _new_body()
        info["root"] = root
        _write_json_atomic(path, info)
        return info
    if info.get("root") != root or info.get("os") != os_name():
        info["root"] = root
        info["os"] = os_name()
        _write_json_atomic(path, info)
    return info


def _same_host(info: dict, root: str) -> bool:
    """True when *info* was written by this host for this data folder."""
    host = info.get("host") or info.get("name")  # older body.json: name = host name
    node = platform.node()
    return bool(node) and host in (node, node[:_NAME_MAX]) \
        and info.get("os") == os_name() and info.get("root") == root


def rename(data_root, name: str) -> dict:
    """Rename this body. ``name`` must be 1..40 printable characters."""
    if not isinstance(name, str) or not (1 <= len(name) <= _NAME_MAX) \
            or not name.isprintable():
        raise ValueError("body name must be 1..40 printable characters")
    info = body_info(data_root)
    info["name"] = name
    _write_json_atomic(Path(data_root) / BODY_FILE, info)
    return info


def bodies(data_root) -> dict:
    """The mind's register of bodies; ``{}`` when missing or unreadable."""
    data = _read_json(Path(data_root) / BODIES_FILE)
    return data if isinstance(data, dict) else {}


def register(data_root, today: str | None = None) -> dict:
    """Upsert this body into ``bodies.json``; write only when it changed."""
    data_root = Path(data_root)
    if today is None:
        today = date.today().isoformat()
    me = body_info(data_root)
    reg = bodies(data_root)
    entry = reg.get(me["body_id"]) if isinstance(reg.get(me["body_id"]), dict) else {}
    new_entry = {
        "name": me["name"],
        "os": me["os"],
        "first_seen": entry.get("first_seen", today),
        "last_seen": today,
    }
    new_reg = dict(reg)
    # Fold earlier registrations of this same body (same name and OS, minted
    # by a flapping fingerprint) into this one, keeping the earliest date.
    for bid, other in reg.items():
        if bid != me["body_id"] and isinstance(other, dict) \
                and (other.get("name"), other.get("os")) == (me["name"], me["os"]):
            new_entry["first_seen"] = min(new_entry["first_seen"], str(other.get("first_seen") or today))
            del new_reg[bid]
    new_reg[me["body_id"]] = new_entry
    if json.dumps(new_reg, sort_keys=True) != json.dumps(reg, sort_keys=True):
        _write_json_atomic(data_root / BODIES_FILE, new_reg)
    return new_reg


def prompt_line(data_root) -> str:
    """One prompt line: the body we are on, and the other bodies we live on.

    Never raises — returns ``''`` on any error. Carries no dates, so the
    cached prefix does not churn day to day.
    """
    try:
        me = body_info(data_root)
        line = f"You are on body '{me['name']}' ({me['os']})."
        others = sorted({(str(v.get("name")), str(v.get("os")))
                         for k, v in bodies(data_root).items()
                         if k != me["body_id"] and isinstance(v, dict)} - {(me["name"], me["os"])})
        if others:
            listing = ", ".join(f"'{n}' ({o})" for n, o in others)
            line += " This mind also lives on: " + listing + "."
        else:
            line += " It lives on no other body."
        return line
    except Exception:
        return ""
