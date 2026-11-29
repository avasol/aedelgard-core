"""Acceptance tests for rollover diagnostic logging (SPEC §2.5)."""
from __future__ import annotations

import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import rollover  # noqa: E402


def test_daily_note_logs_warning_on_unwritable_dir(tmp_path, caplog):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("file blocking daily note", encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="aedelgard.rollover"):
        rollover.daily_note(blocker, "rollover test note")
    assert any(
        rec.levelno >= logging.WARNING and "daily_note" in rec.getMessage()
        for rec in caplog.records
    )


def test_archive_async_logs_warning_when_no_running_event_loop(caplog):
    with caplog.at_level(logging.WARNING, logger="aedelgard.rollover"):
        rollover.archive_async("tower", [{"role": "user", "content": "hi"}])
    assert any(
        rec.levelno >= logging.WARNING and "archive" in rec.getMessage().lower()
        for rec in caplog.records
    )
