"""THE CLERK'S OWN BOOK: request lines go to access.log, not body.log.

2026-10-01: 1,245 of 2,046 body.log lines were /api/usage, /api/compass and
/api/sync/shadow 200s, because the packaged launcher's _WerkzeugRelay
re-emitted every werkzeug line under aedelgard.tower before the quiet filter
could run. Contract:
  1. Every access line (any status) is written to access.log.
  2. 2xx/3xx stop there; 4xx/5xx also reach body.log (they are signal).
  3. quiet_log_noise() retires the launcher's relay, so nothing bypasses this.
  4. Non-access werkzeug messages still pass; the dev banner is dropped.
"""
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import stdio_guard as sg  # noqa: E402

OK = '127.0.0.1 - - [01/Oct/2026 17:26:33] "GET /api/usage HTTP/1.1" 200 -'
ERR = '127.0.0.1 - - [01/Oct/2026 17:26:33] "POST /api/keys HTTP/1.1" 500 -'


def _rec(msg):
    return logging.LogRecord("werkzeug", logging.INFO, __file__, 1, msg, None, None)


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


def _capture_access():
    cap = _Capture()
    lg = sg._access_logger()
    lg.addHandler(cap)
    return lg, cap


def test_success_goes_to_access_log_only():
    lg, cap = _capture_access()
    try:
        keep = sg._WerkzeugPollFilter().filter(_rec(OK))
    finally:
        lg.removeHandler(cap)
    assert keep is False
    assert cap.lines == [OK]


def test_error_goes_to_both():
    lg, cap = _capture_access()
    try:
        keep = sg._WerkzeugPollFilter().filter(_rec(ERR))
    finally:
        lg.removeHandler(cap)
    assert keep is True
    assert cap.lines == [ERR]


def test_ansi_is_stripped_everywhere():
    lg, cap = _capture_access()
    rec = _rec('127.0.0.1 - - [x] "GET /nope HTTP/1.1" \x1b[33m404\x1b[0m -')
    try:
        keep = sg._WerkzeugPollFilter().filter(rec)
    finally:
        lg.removeHandler(cap)
    assert keep is True
    assert "\x1b" not in cap.lines[0] and "\x1b" not in rec.getMessage()


def test_access_logger_never_propagates_to_body_log():
    assert sg._access_logger().propagate is False


def test_quiet_log_noise_retires_the_launcher_relay():
    wz = logging.getLogger("werkzeug")

    class _WerkzeugRelay(logging.Filter):  # same name as body_launch's
        def filter(self, record):
            return False

    wz.addFilter(_WerkzeugRelay())
    wz.propagate = False
    sg.quiet_log_noise()
    names = [type(f).__name__ for f in wz.filters]
    assert "_WerkzeugRelay" not in names
    assert names.count("_WerkzeugPollFilter") == 1
    assert wz.propagate is True


def test_attach_access_log_writes_a_file(tmp_path):
    sg.attach_access_log(tmp_path)
    sg.attach_access_log(tmp_path)  # idempotent
    sg._WerkzeugPollFilter().filter(_rec(OK))
    lg = sg._access_logger()
    files = [h for h in lg.handlers if getattr(h, "baseFilename", "").startswith(str(tmp_path))]
    assert len(files) == 1
    files[0].flush()
    assert "/api/usage" in (tmp_path / "access.log").read_text(encoding="utf-8")
    for h in files:
        lg.removeHandler(h)
        h.close()


def test_main_attaches_the_access_log():
    main = (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")
    assert "attach_access_log(" in main
