"""THE QUENCHED LAMP & THE CRIER (v0.21.11).

1. THE QUENCHED LAMP — the keybar's turn-long 'weaving…' pin was redundant
   ceremony once THE HERALDS (v0.21.9) floated the live truth ("the brain is
   weaving… 1m 21s") in a bubble. The lamp is out: the keybar never changes
   during a turn.

2. THE CRIER — the body updated itself three times on 2026-07-16 and never
   once said so. Now curated notes (packaging/common/whatsnew.json) ride
   inside the package; boot detects the version crossing against
   <data dir>/crier_state.json and speaks ONCE — a daily-log line for the
   mind, a one-shot clickable toast for the human — then falls silent until
   the next update.
"""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import crier  # noqa: E402
import _tower_source  # noqa: E402

TPL = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")


# ── the quenched lamp ─────────────────────────────────────────────────────

def test_the_lamp_is_quenched():
    # No turn-long status pin: the send path must not touch the keybar.
    assert "setStatus('weaving" not in TPL
    # The heralds still carry the live truth.
    assert "bubble('the brain is weaving" in TPL
    assert "bubble('reaching for the mind" in TPL


# ── the crier: baked notes ────────────────────────────────────────────────

def test_whatsnew_notes_are_baked_and_well_formed():
    p = ROOT / "packaging" / "common" / "whatsnew.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["version"].strip()
    assert d["name"].strip()
    assert isinstance(d["lines"], list) and d["lines"]


def test_spec_ships_the_notes():
    spec = (ROOT / "packaging" / "common" / "aedelgard_body.spec").read_text(
        encoding="utf-8")
    assert "whatsnew.json" in spec


def test_boot_calls_the_crier():
    boot = (ROOT / "harness" / "boot.py").read_text(encoding="utf-8")
    assert "crier.cry(config_dir, memory_dir)" in boot


# ── the crier: crossing detection (never raises, speaks once) ─────────────

@pytest.fixture
def mind(tmp_path, monkeypatch):
    config = tmp_path / "config"
    memory = tmp_path / "memory"
    config.mkdir()
    memory.mkdir()
    notes = tmp_path / "whatsnew.json"
    notes.write_text(json.dumps({
        "version": "0.21.11",
        "name": "THE TEST CRIER",
        "lines": ["first line", "second line"],
    }), encoding="utf-8")
    monkeypatch.setattr(crier, "_notes_path", lambda: notes)
    return config, memory, notes


def test_source_runs_never_cry(mind, monkeypatch):
    config, memory, _ = mind
    for v in ("", "dev", "0.0.0"):
        monkeypatch.setenv("AEDELGARD_BODY_VERSION", v)
        assert crier.cry(config, memory) is False
    assert not (config.parent / crier.STATE_NAME).exists()


def test_crossing_announces_once_in_both_voices(mind, monkeypatch):
    config, memory, _ = mind
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", "0.21.11")
    assert crier.cry(config, memory) is True

    # THE QUIET WINDOW (2026-10-25): one terse daily-log line, no notes, no toast.
    logs = list(memory.glob("*.md"))
    assert len(logs) == 1
    text = logs[0].read_text(encoding="utf-8")
    assert "Body now runs v0.21.11." in text and "first line" not in text
    p = crier.pending(config)
    assert p["toast_pending"] is False
    assert p["version"] == "0.21.11"
    assert p["name"] == "THE TEST CRIER"
    assert p["lines"] == ["first line", "second line"]

    # The crier speaks ONCE: a second boot is silent, no duplicate log line.
    assert crier.cry(config, memory) is False
    assert logs[0].read_text(encoding="utf-8").count("Body now runs") == 1


def test_dismiss_silences_this_version_forever(mind, monkeypatch):
    config, memory, _ = mind
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", "0.21.11")
    crier.cry(config, memory)
    crier.dismiss(config)
    assert crier.pending(config)["toast_pending"] is False
    # And a later boot of the same version does not resurrect it.
    assert crier.cry(config, memory) is False
    assert crier.pending(config)["toast_pending"] is False


def test_notes_drift_stays_honestly_silent(mind, monkeypatch):
    # The running build is NEWER than the baked notes describe (or an install
    # predates the crier). Record the crossing, say nothing, don't re-check.
    config, memory, _ = mind
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", "0.21.12")
    assert crier.cry(config, memory) is False
    assert not list(memory.glob("*.md"))
    assert crier.pending(config)["toast_pending"] is False
    state = json.loads((config.parent / crier.STATE_NAME).read_text())
    assert state["version"] == "0.21.12"


def test_v_prefix_normalized(mind, monkeypatch):
    config, memory, _ = mind
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", "v0.21.11")
    assert crier.cry(config, memory) is True


def test_crier_never_raises_on_broken_state(mind, monkeypatch):
    config, memory, _ = mind
    (config.parent / crier.STATE_NAME).write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", "0.21.11")
    assert crier.cry(config, memory) is True  # broken state == no state


# ── the crier: the update log (2026-11-27, read on the Status page only) ───

def _log_rows(config):
    path = config.parent / crier.LOG_NAME
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def test_a_crossing_appends_exactly_one_row_with_its_notes(mind, monkeypatch):
    config, memory, _ = mind
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", "0.21.11")
    assert crier.cry(config, memory) is True
    (row,) = _log_rows(config)
    assert row["version"] == "0.21.11" and row["name"] == "THE TEST CRIER"
    assert row["lines"] == ["first line", "second line"]
    assert row["applied_at"][:4].isdigit() and "T" in row["applied_at"]
    # a second boot on the same version appends nothing
    assert crier.cry(config, memory) is False
    assert len(_log_rows(config)) == 1


def test_a_version_whose_notes_do_not_match_is_logged_without_notes(mind, monkeypatch):
    config, memory, _ = mind
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", "0.21.12")
    assert crier.cry(config, memory) is False          # still silent in the daily log
    (row,) = _log_rows(config)
    assert row["version"] == "0.21.12" and row["name"] == "" and row["lines"] == []
    assert crier.cry(config, memory) is False
    assert len(_log_rows(config)) == 1


def test_source_runs_log_nothing(mind, monkeypatch):
    config, memory, _ = mind
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", "dev")
    crier.cry(config, memory)
    assert _log_rows(config) == []


def test_a_log_that_cannot_be_written_does_not_stop_the_crossing(mind, monkeypatch):
    config, memory, _ = mind
    (config.parent / crier.LOG_NAME).mkdir()             # a folder where the file should be
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", "0.21.11")
    assert crier.cry(config, memory) is True
    assert "Body now runs v0.21.11." in next(memory.glob("*.md")).read_text(encoding="utf-8")
    assert crier.update_log(config) == []


def test_update_log_reads_newest_first_and_skips_what_it_cannot_read(mind):
    config, _, _ = mind
    path = config.parent / crier.LOG_NAME
    path.write_text("\n".join([
        json.dumps({"version": "1.0.0", "applied_at": "2026-11-01T08:00:00", "name": "one", "lines": ["a"]}),
        "{not json", json.dumps(["a", "list"]), json.dumps({"applied_at": "x"}),
        json.dumps({"version": "v1.0.1", "applied_at": "2026-11-02T08:00:00", "name": 7, "lines": "nope"}),
    ]) + "\n", encoding="utf-8")
    got = crier.update_log(config)
    assert [r["version"] for r in got] == ["1.0.1", "1.0.0"]
    assert got[0] == {"version": "1.0.1", "applied_at": "2026-11-02T08:00:00", "name": "7", "lines": []}
    assert crier.update_log(config, limit=1) == got[:1]
    assert crier.update_log(config.parent / "nowhere" / "config") == []
    assert crier.update_log(None) == []


# ── the crier: the UI voice ───────────────────────────────────────────────

def test_chat_ui_no_longer_shows_the_crier():
    # THE QUIET WINDOW: release notes never pop up; see test_quiet_window.py.
    assert "/api/whatsnew" not in TPL


def test_tower_serves_the_crier():
    app = _tower_source.read()
    assert '"/api/whatsnew"' in app
    assert '"/api/whatsnew/seen"' in app
    assert "crier.pending" in app and "crier.dismiss" in app
