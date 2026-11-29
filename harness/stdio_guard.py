"""THE COMMON TONGUE (v0.19.2) — a Unicode mind must never die on an ASCII pipe.

Field wound (2026-07-12, the first family user): a freshly updated body on
Windows answered "Who am I?" with `'ascii' codec can't encode character
'\\u25b8' in position 42` — the model's own text contained a ▸, some stream
in the process had been born with an ASCII encoder (the legacy updater
relaunched the new body with degraded pipes), and the entire turn died for
one triangle. A garbled glyph in a log is a scratch; a UnicodeEncodeError
mid-turn is a lost reply.

Two guards, called once at boot:

- harden_stdio(): every std stream that exists is reconfigured to UTF-8 with
  errors="replace". Streams that can't be reconfigured are re-wrapped; streams
  that are None or fake (PyInstaller windowed NullWriter) are left alone.
- attach_file_log(data_dir): a windowed body has no console — without this,
  every log line (including the traceback that would have named this very
  bug's frame) vanishes into a NullWriter. Rotating file in the user's own
  data dir; UTF-8, errors="replace", never raises.
"""

from __future__ import annotations

import io
import logging
import sys
from pathlib import Path

log = logging.getLogger("aedelgard.stdio")


def harden_stdio() -> None:
    """Force UTF-8 + errors='replace' on stdout/stderr wherever possible."""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            continue
        try:
            # TextIOWrapper (Python 3.7+): the clean path.
            stream.reconfigure(encoding="utf-8", errors="replace")
            continue
        except Exception:
            pass
        try:
            # Fallback: re-wrap the underlying buffer if one exists.
            buf = getattr(stream, "buffer", None)
            if buf is not None:
                setattr(sys, name, io.TextIOWrapper(
                    buf, encoding="utf-8", errors="replace",
                    line_buffering=True))
        except Exception:
            # A fake/odd stream (NullWriter etc.) — it never encodes, so it
            # was never the danger. Leave it be.
            pass


def heal_legacy_env() -> None:
    """THE TRUE NAME (v0.21.2): the body's env family is AEDELGARD_*.

    Old installs, dev scripts, and docker setups may still export the
    GALADRIEL_* lineage names. Two lines heal the legacy at startup: every
    GALADRIEL_<X> is mirrored to AEDELGARD_<X> unless the true name is
    already set. Readers throughout the body use AEDELGARD_* only."""
    import os
    for _k, _v in list(os.environ.items()):
        if _k.startswith("GALADRIEL_"):
            os.environ.setdefault("AEDELGARD_" + _k[len("GALADRIEL_"):], _v)


# THE SILENCED CLERK (v0.24.0, 2026-07-31): the
# per-path whitelist below kept losing to new pollers (/api/compass every
# 30s flooded body.log after THE CHART shipped). Werkzeug SUCCESS access
# lines are now dropped CATEGORICALLY — every 2xx/3xx, every path. Errors
# (4xx/5xx) still log: the werkzeug 500 line is how the 2026-07-31 /keys
# bug was confirmed. _POLL_PATHS is retained only as documentation of the
# original wound (v0.21.2).
_POLL_PATHS = ("/api/usage", "/api/sync/shadow", "/api/history", "/api/model")

# An access line looks like: 127.0.0.1 - - [date] "GET /path HTTP/1.1" 200 -
_ACCESS_OK_RE = None  # compiled lazily in the filter

# werkzeug's startup banner: correct in general, misleading for a
# loopback-only single-user control surface, and ANSI-stained in a file.
# Our own "Tower UI starting on http://..." line carries the real info.
_BANNER_MARKS = ("This is a development server",
                 "Press CTRL+C to quit",
                 "* Running on")


# THE CLERK'S OWN BOOK (2026-10-01: "valuable, just not THAT valuable
# in body.log"): every access line, every status, goes to <data>/access.log.
# body.log keeps only errors (4xx/5xx). The categorical silence above had been
# dead in the packaged body since body_launch's _WerkzeugRelay re-emitted
# every werkzeug line under aedelgard.tower BEFORE this filter could run
# (1,245 of 2,046 body.log lines that day were /api/usage, /api/compass and
# /api/sync/shadow 200s).
ACCESS_LOGGER = "aedelgard.access"
_ACCESS_ANY_RE = None


def _access_logger() -> logging.Logger:
    lg = logging.getLogger(ACCESS_LOGGER)
    lg.propagate = False  # never back into body.log
    if not lg.handlers:
        lg.addHandler(logging.NullHandler())  # until attach_access_log runs
    lg.setLevel(logging.INFO)
    return lg


def attach_access_log(data_dir: str | Path, filename: str = "access.log") -> None:
    """A rotating access.log beside body.log (2 MB x 3). Best-effort."""
    try:
        from logging.handlers import RotatingFileHandler
        lg = _access_logger()
        target = str(Path(data_dir) / filename)
        for h in lg.handlers:
            if getattr(h, "baseFilename", None) == str(Path(target).resolve()):
                return  # idempotent
        handler = RotatingFileHandler(target, maxBytes=2_000_000, backupCount=3,
                                      encoding="utf-8", errors="replace")
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s",
                                               datefmt="%Y-%m-%d %H:%M:%S"))
        lg.addHandler(handler)
    except Exception:
        pass


class _WerkzeugPollFilter(logging.Filter):
    """Route werkzeug access lines to access.log; keep only errors in body.log.

    Every access line (any status) is written to the aedelgard.access logger.
    Successful ones (2xx/3xx) then stop there; errors continue to body.log too.
    The dev-server banner is dropped. Non-access werkzeug messages pass through.
    History: THE QUIET LOG (v0.21.2) dropped a per-path list, THE SILENCED
    CLERK (v0.24.0) dropped every success; THE CLERK'S OWN BOOK keeps them, apart.

    THE QUIET LOG (v0.21.2) started with a per-path whitelist; THE SILENCED
    CLERK (v0.24.0) made it categorical after the whitelist lost to every
    newly added poller (field report, 2026-07-31:
    /api/compass 200s every 30s). Success is not signal on a loopback-only
    single-user control surface. Errors (4xx/5xx) and every non-access
    werkzeug message still log — those ARE signal."""

    def filter(self, record: logging.LogRecord) -> bool:  # True = keep
        global _ACCESS_OK_RE
        try:
            msg = record.getMessage()
        except Exception:
            return True
        global _ACCESS_ANY_RE, _ANSI_RE
        if _ACCESS_OK_RE is None:
            import re as _re
            # 'HTTP/1.1" 2xx' / '" 3xx' tail of a successful access line.
            _ACCESS_OK_RE = _re.compile(r'HTTP/[0-9.]+"\s+[23]\d\d\b')
            _ACCESS_ANY_RE = _re.compile(r'HTTP/[0-9.]+"\s+\d{3}\b')
        if _ANSI_RE is None:
            import re as _re
            _ANSI_RE = _re.compile(r"\x1b\[[0-9;]*m")
        if any(mark in msg for mark in _BANNER_MARKS):
            return False
        clean = _ANSI_RE.sub("", msg)
        if _ACCESS_ANY_RE.search(clean):
            try:
                _access_logger().info(clean)
            except Exception:
                pass
            if _ACCESS_OK_RE.search(clean):
                return False
        if clean != msg:
            record.msg, record.args = clean, ()
        return True


def quiet_log_noise() -> None:
    """Silence known log spam without losing forensic signal. Called once at
    boot, after basicConfig:
    - httpx per-request INFO lines -> WARNING (transient relay failures are
      preserved by the provider's own warning, providers.py relay path).
    - werkzeug polling-endpoint 200s -> filtered (see _WerkzeugPollFilter)."""
    logging.getLogger("httpx").setLevel(logging.WARNING)
    wz = logging.getLogger("werkzeug")
    # The packaged launcher installs a relay that re-emits EVERY werkzeug line
    # under aedelgard.tower and swallows the original, so no filter after it
    # ever ran. Retire it here (the Mind owns logging policy; the Shell only
    # bootstraps) and let kept lines (errors) propagate to body.log normally.
    for f in list(wz.filters):
        if type(f).__name__ in ("_WerkzeugRelay", "_WerkzeugPollFilter"):
            wz.removeFilter(f)
    wz.addFilter(_WerkzeugPollFilter())
    wz.propagate = True
    _access_logger()


_ANSI_RE = None  # compiled lazily; regex import stays at module top


class _StripAnsiFormatter(logging.Formatter):
    """File logs are read in Notepad, not a terminal: strip ANSI colour
    escapes (werkzeug tints its banner) so body.log stays clean text."""

    def format(self, record: logging.LogRecord) -> str:
        global _ANSI_RE
        if _ANSI_RE is None:
            import re
            _ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
        return _ANSI_RE.sub("", super().format(record))


def attach_file_log(data_dir: str | Path, filename: str = "body.log") -> None:
    """Attach a rotating UTF-8 file handler to the root logger. Best-effort:
    a body that cannot write its log still runs."""
    try:
        from logging.handlers import RotatingFileHandler
        logs_dir = Path(data_dir) / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            logs_dir / filename, maxBytes=1_000_000, backupCount=2,
            encoding="utf-8", errors="replace")
        handler.setFormatter(_StripAnsiFormatter(
            "%(asctime)s [%(name)s] %(levelname)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S"))
        logging.getLogger().addHandler(handler)
    except Exception:
        pass
