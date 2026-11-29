"""Atomic text writes for small state files shared between threads."""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

# Windows refuses os.replace while another handle has the target open. A
# reader holds these small files for microseconds, so a few short waits
# (75 ms in total at worst) let the write through.
_REPLACE_WAITS = (0.005, 0.01, 0.02, 0.04)


def write_text_atomic(path: str | Path, text: str) -> None:
    """Write ``text`` to ``path`` via a temp file in the same dir + ``os.replace``.

    Readers see either the old file or the new one, never a torn write. The
    replace is retried briefly on PermissionError (see _REPLACE_WAITS). The
    temp file is removed if anything fails before the replace; the error is
    re-raised so the caller decides whether a failed save matters.
    """
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        for wait in _REPLACE_WAITS:
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                time.sleep(wait)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
