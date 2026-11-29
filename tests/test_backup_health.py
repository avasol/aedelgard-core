"""THE LOUD SHADOW — acceptance tests (written before the change).

The continuous cloud backup (the Living Shadow) records failures on a UI
chip, but the mind itself never mentions them. A backup can fail for weeks
while nobody looks at the chip. Now: the shadow records when a push last
SUCCEEDED, and the morning and goodnight routines carry one plain warning
when the backup has not succeeded for over a day, has never succeeded
despite trying, or was paused. No warning when backup is healthy or when the
user turned it off themselves.
"""
from pathlib import Path

from harness import mind_sync as ms

ROOT = Path(__file__).resolve().parent.parent
NOW = 1_800_000_000.0
DAY = 86400.0


def test_healthy_is_silent():
    assert ms.backup_health_note({"continuous": True, "last_ok_at": NOW - 3600,
                                  "last_result": "ok sha256:abc"}, NOW) == ""


def test_recent_success_with_transient_error_is_silent():
    assert ms.backup_health_note({"continuous": True, "last_ok_at": NOW - 3600,
                                  "last_result": "error: timeout"}, NOW) == ""


def test_stale_success_with_error_warns_with_age_and_reason():
    note = ms.backup_health_note({"continuous": True, "last_ok_at": NOW - 3 * DAY,
                                  "last_result": "error: 503 broker down"}, NOW)
    assert "BACKUP" in note
    assert "3 day" in note
    assert "503 broker down" in note


def test_never_succeeded_but_trying_warns():
    note = ms.backup_health_note({"continuous": True, "last_ok_at": 0.0,
                                  "last_result": "error: 401"}, NOW)
    assert "never" in note.lower() and "401" in note


def test_never_tried_is_silent():
    assert ms.backup_health_note({"continuous": True, "last_ok_at": 0.0,
                                  "last_result": ""}, NOW) == ""


def test_paused_warns():
    note = ms.backup_health_note({"continuous": False, "last_ok_at": NOW - 3600,
                                  "last_result": "paused: the vault holds another mind"}, NOW)
    assert "paused" in note.lower() and "another mind" in note


def test_user_turned_off_is_silent():
    assert ms.backup_health_note({"continuous": False, "last_ok_at": NOW - 9 * DAY,
                                  "last_result": "ok sha256:abc"}, NOW) == ""


def test_missing_keys_tolerated():
    assert ms.backup_health_note({}, NOW) == ""


def test_note_is_one_line_and_bounded():
    note = ms.backup_health_note({"continuous": True, "last_ok_at": NOW - 2 * DAY,
                                  "last_result": "error: " + "x" * 2000}, NOW)
    assert "\n" not in note and len(note) < 700


def test_shadow_records_last_success_and_routines_carry_the_note():
    src = (ROOT / "harness" / "scheduler.py").read_text(encoding="utf-8")
    assert 'state["last_ok_at"]' in src
    assert src.count("_backup_note()") >= 2  # morning + goodnight
    assert "backup_health_note" in src


def test_upgraded_body_uses_last_push_at_as_last_success():
    # Review finding 2026-10-06: bodies sealed before last_ok_at existed only
    # carry last_push_at, which the shadow loop sets ONLY on success. Without
    # the fallback every upgraded body with one transient error would be told
    # its backup has "never succeeded".
    assert ms.backup_health_note({"continuous": True, "last_push_at": NOW - 3600,
                                  "last_result": "error: timeout"}, NOW) == ""
    note = ms.backup_health_note({"continuous": True, "last_push_at": NOW - 4 * DAY,
                                  "last_result": "error: timeout"}, NOW)
    assert "4 day" in note
