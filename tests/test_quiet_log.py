"""THE QUIET LOG (v0.21.2) — body.log must carry signal, not polling spam.

Field report (2026-07-15, field body.log): /api/usage polled
every ~12s and /api/sync/shadow every ~30s, each logged by werkzeug — ~300
worthless lines an hour. httpx added a line per relay request. The trim:
successful polls filtered, httpx at WARNING, and the provider's own warning
preserves the only forensic trace of a transient relay failure (the 502
that recovered on retry would otherwise vanish from the log entirely).
"""

import logging

from harness.stdio_guard import _WerkzeugPollFilter, quiet_log_noise


def _rec(msg: str) -> logging.LogRecord:
    return logging.LogRecord("werkzeug", logging.INFO, "", 0, msg, None, None)


class TestWerkzeugPollFilter:
    def setup_method(self):
        self.f = _WerkzeugPollFilter()

    def test_drops_successful_usage_poll(self):
        assert not self.f.filter(
            _rec('127.0.0.1 - - [15/Jul/2026 10:58:52] "GET /api/usage HTTP/1.1" 200 -'))

    def test_drops_successful_shadow_poll(self):
        assert not self.f.filter(
            _rec('127.0.0.1 - - [15/Jul/2026 10:59:04] "GET /api/sync/shadow HTTP/1.1" 200 -'))

    def test_drops_304_poll(self):
        assert not self.f.filter(
            _rec('127.0.0.1 - - [15/Jul/2026 10:59:04] "GET /api/usage HTTP/1.1" 304 -'))

    def test_keeps_failing_poll(self):
        # A poll endpoint returning 5xx is a real signal — never filtered.
        assert self.f.filter(
            _rec('127.0.0.1 - - [15/Jul/2026 10:59:04] "GET /api/usage HTTP/1.1" 500 -'))

    def test_drops_all_successful_access_lines(self):
        # THE SILENCED CLERK (v0.24.0): success is not signal — 2xx/3xx
        # access lines drop for EVERY path, not just whitelisted pollers.
        assert not self.f.filter(
            _rec('127.0.0.1 - - [15/Jul/2026 10:59:04] "GET /setup HTTP/1.1" 200 -'))
        assert not self.f.filter(
            _rec('127.0.0.1 - - [15/Jul/2026 10:59:04] "POST /api/chat HTTP/1.1" 200 -'))

    def test_never_raises_on_odd_records(self):
        assert self.f.filter(_rec("plain non-access-log message"))

    def test_drops_history_and_model_polls(self):
        # chat.html polls /api/history every ~5s and /api/model every ~60s
        assert not self.f.filter(
            _rec('127.0.0.1 - - [15/Jul/2026 18:20:26] "GET /api/history?channel=tower HTTP/1.1" 200 -'))
        assert not self.f.filter(
            _rec('127.0.0.1 - - [15/Jul/2026 18:21:20] "GET /api/model HTTP/1.1" 200 -'))

    def test_drops_page_load_one_shots_too(self):
        # Formerly kept (v0.21.2); revoked 2026-07-31 — /api/compass 200s
        # every 30s were flooding body.log (field report).
        assert not self.f.filter(
            _rec('127.0.0.1 - - [15/Jul/2026 18:20:21] "GET /api/compass HTTP/1.1" 200 -'))
        assert not self.f.filter(
            _rec('127.0.0.1 - - [15/Jul/2026 18:20:22] "GET /api/cascade/summary?channel=tower&days=14 HTTP/1.1" 200 -'))

    def test_keeps_errors_on_any_path(self):
        # 4xx/5xx ARE signal — the werkzeug 500 confirmed the 2026-07-31
        # /api/keys bug. They must survive the categorical silence.
        assert self.f.filter(
            _rec('127.0.0.1 - - [31/Jul/2026 15:27:33] "POST /api/keys HTTP/1.1" 500 -'))
        assert self.f.filter(
            _rec('127.0.0.1 - - [31/Jul/2026 15:27:33] "GET /nope HTTP/1.1" 404 -'))

    def test_drops_dev_server_banner(self):
        assert not self.f.filter(_rec(
            "\x1b[31m\x1b[1mWARNING: This is a development server. "
            "Do not use it in a production deployment.\x1b[0m"))
        assert not self.f.filter(_rec("\x1b[33mPress CTRL+C to quit\x1b[0m"))
        assert not self.f.filter(_rec(" * Running on http://127.0.0.1:8080"))


class TestStripAnsiFormatter:
    def test_ansi_codes_removed_from_file_lines(self):
        from harness.stdio_guard import _StripAnsiFormatter
        f = _StripAnsiFormatter("%(message)s")
        rec = _rec("\x1b[31m\x1b[1mred and bold\x1b[0m plain")
        assert f.format(rec) == "red and bold plain"

    def test_plain_text_untouched(self):
        from harness.stdio_guard import _StripAnsiFormatter
        f = _StripAnsiFormatter("%(message)s")
        rec = _rec("nothing to strip — corridors 🧭 intact")
        assert f.format(rec) == "nothing to strip — corridors 🧭 intact"


class TestQuietLogNoise:
    def test_httpx_demoted_to_warning(self):
        quiet_log_noise()
        assert logging.getLogger("httpx").level == logging.WARNING

    def test_werkzeug_carries_the_filter(self):
        quiet_log_noise()
        flt = logging.getLogger("werkzeug").filters
        assert any(isinstance(x, _WerkzeugPollFilter) for x in flt)

    def test_idempotent_enough(self):
        # Calling twice must not raise; duplicate filters are harmless
        # (both return the same verdict) but we assert it stays callable.
        quiet_log_noise()
        quiet_log_noise()


class TestLoggerNamespace:
    def test_no_galadriel_loggers_left_in_the_body(self):
        """The body is Aedelgard; its log speaks as aedelgard.* — the engine
        lineage lives in LINEAGE.md, not in every log line."""
        import pathlib
        root = pathlib.Path(__file__).resolve().parents[1]
        offenders = []
        for sub in ("harness", "tower", "discord_bot", "packaging"):
            for py in (root / sub).rglob("*.py"):
                if 'getLogger("galadriel' in py.read_text(encoding="utf-8"):
                    offenders.append(str(py))
        main_py = root / "main.py"
        if 'getLogger("galadriel' in main_py.read_text(encoding="utf-8"):
            offenders.append(str(main_py))
        assert not offenders, f"galadriel logger names remain: {offenders}"
