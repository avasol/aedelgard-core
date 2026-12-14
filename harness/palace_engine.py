"""Which memory library last wrote a palace, and refusing one that is too new.

Aedelgard is moving its palace from a patched mempalace 3.8 to upstream
mempalace 3.12. A body upgraded to the new library records that in
``palace/.aedelgard_engine.json``. A body on an older library must never open
such a palace: one mind can live in several bodies, and a body that has not
been updated yet would otherwise read, and write to, a palace stored in a
format it does not know.

This module is that guard. It shipped (the bridge, 1.28.177) before any body
wrote the marker, so bodies already in users' hands know to stop. A body on
3.12 writes the marker when it creates a palace, and after it has upgraded an
older one (harness/palace_upgrade.py). A palace without a marker was written by
an older body.

The marker rides inside ``palace/``, so mind archives carry it and
``mind_sync.restore_mind_zip`` can refuse an archive the same way.
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger("aedelgard.palace.engine")

MARKER = ".aedelgard_engine.json"
# The embedder every Aedelgard palace was built with (ChromaDB's all-MiniLM-L6-v2,
# bundled under packaging/common/onnx_models). Named explicitly so an upstream
# change of default can never re-embed a palace behind the user's back.
EMBEDDING_MODEL = "minilm"

REFUSAL = ("This memory was updated by a newer Aedelgard (memory library {theirs}, "
           "this body has {ours}). Update this body to open it. Nothing was changed.")


class PalaceTooNew(RuntimeError):
    """The palace was written by a newer memory library than this body has."""


def _version(text) -> tuple[int, int] | None:
    """Major and minor of a version string such as '3.12.0'; None if unreadable."""
    try:
        major, minor = str(text).split(".")[:2]
        return int(major), int(minor)
    except (TypeError, ValueError):
        return None


def installed_version() -> str:
    import mempalace
    return mempalace.__version__


def read_marker(palace_dir) -> dict | None:
    """The palace's engine marker, or None if it has none or it is unreadable."""
    try:
        data = json.loads((Path(palace_dir) / MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def refusal(marker: dict | None, ours: str | None = None) -> str | None:
    """The message to show when *marker* is newer than this body, else None.

    A marker we cannot read is not proof of anything, so it does not refuse.
    """
    if not marker:
        return None
    theirs = marker.get("library_version")
    ours = ours or installed_version()
    t, o = _version(theirs), _version(ours)
    if t is None or o is None or t <= o:
        return None
    return REFUSAL.format(theirs=theirs, ours=ours)


RESTORE_REFUSAL = ("The memory here was updated by a newer Aedelgard (memory library {here}); "
                   "this backup is from an older one ({theirs}). Restoring it over the newer "
                   "memory would mix the two formats. Nothing was changed.")


def restore_refusal(archive: dict | None, destination: dict | None) -> str | None:
    """The message when restoring an archive's palace would overwrite a palace
    a newer library already wrote (an archive without a marker is older), else None."""
    here = _version((destination or {}).get("library_version"))
    if here is None:
        return None
    theirs = (archive or {}).get("library_version")
    t = _version(theirs)
    if t is not None and t >= here:
        return None
    return RESTORE_REFUSAL.format(here=destination["library_version"],
                                  theirs=theirs or "no engine marker")


UPGRADE_FAILED_FLAG = ".aedelgard_upgrade_failed.json"


class PalaceClosed(RuntimeError):
    """The last upgrade of this palace failed; it stays closed until one succeeds."""


def check(palace_dir) -> None:
    """Raise PalaceTooNew if this body must not open *palace_dir*, and
    PalaceClosed while a failed upgrade (harness/palace_upgrade.py) has it shut."""
    message = refusal(read_marker(palace_dir))
    if message:
        raise PalaceTooNew(message)
    if (Path(palace_dir) / UPGRADE_FAILED_FLAG).is_file():
        raise PalaceClosed("The memory update stopped and your memories were put back as they were. "
                           "They stay closed until the update succeeds; recall uses the journal.")


def mark(palace_dir, extra: dict | None = None) -> None:
    """Record this library as the palace's last writer. Never raises: the
    marker is a guard for other bodies, not a reason to fail an open."""
    try:
        ours = installed_version()
        found = read_marker(palace_dir)
        if found and found.get("library_version") == ours and not extra:
            return
        if not Path(palace_dir).is_dir():
            return
        data = {"engine": "mempalace", "library_version": ours,
                "embedding_model": os.environ.get("MEMPALACE_EMBEDDING_MODEL", EMBEDDING_MODEL),
                "marked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **(extra or {})}
        tmp = Path(palace_dir) / (MARKER + ".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, Path(palace_dir) / MARKER)
    except Exception as e:
        log.warning("palace engine marker not written in %s: %s", palace_dir, e)


_installed = False


def install_guard() -> None:
    """Run ``check`` before mempalace opens any palace in this process.

    Every ChromaDB client mempalace builds (its backend cache and the MCP
    server's) runs ``ChromaBackend._prepare_palace_for_open`` first, in 3.8 and
    in 3.12; after it, the palace is marked as this library's. Idempotent.
    Never raises at install: if mempalace's shape changed, it logs loudly and
    the palace opens unguarded rather than not at all.
    """
    global _installed
    if _installed:
        return
    os.environ.setdefault("MEMPALACE_EMBEDDING_MODEL", EMBEDDING_MODEL)
    try:
        from mempalace.backends.chroma import ChromaBackend
        original = ChromaBackend._prepare_palace_for_open
    except Exception as e:
        log.error("palace engine guard NOT installed (%s: %s)", type(e).__name__, e)
        return

    def _prepare_palace_for_open(palace_path):
        check(palace_path)
        fresh = not (Path(palace_path) / "chroma.sqlite3").exists()
        out = original(palace_path)
        if fresh:  # an existing palace is marked only by the upgrade, after it verifies
            mark(palace_path)
        return out

    ChromaBackend._prepare_palace_for_open = staticmethod(_prepare_palace_for_open)
    _installed = True
