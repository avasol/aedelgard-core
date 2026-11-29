"""The mission canopy does not parse the whole journal to find three decisions.

collect_mission_events keeps the three newest "decision required" rows (journal
lines carrying an [[options: ...]] marker). It used to read and JSON-parse
every line of every day-file on every call: 3.4 s on a 133-file, 334 MB
journal, and slower each day. The parse count is asserted here because a small
test journal is fast either way.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import mission_events  # noqa: E402

PLAIN_PER_DAY = 200


def _row(ts, content):
    return json.dumps({"ts": ts, "role": "assistant", "channel": "tower", "content": content})


def _journal(tmp_path, days):
    """days: {"2026-11-01": [marker rows...]}; every day also gets plain rows."""
    jdir = tmp_path / "memory" / "journal"
    jdir.mkdir(parents=True)
    for day, marked in days.items():
        plain = [_row(f"{day}T08:00:{i % 60:02d}Z", f"plain line {i}") for i in range(PLAIN_PER_DAY)]
        (jdir / f"{day}.jsonl").write_text("\n".join(plain + marked) + "\n", encoding="utf-8")
    return tmp_path


def _decisions(root):
    return [e for e in mission_events.collect_mission_events(root) if e["kind"] == "decision.required"]


def _mark(ts, label):
    return _row(ts, f"Ready.\n\n[[options: {label} | Other]]")


def test_the_three_newest_decisions_across_days(tmp_path):
    root = _journal(tmp_path, {
        "2026-11-01": [_mark("2026-11-01T10:00:00Z", "one")],
        "2026-11-02": [_mark("2026-11-02T10:00:00Z", "two"), _mark("2026-11-02T11:00:00Z", "three")],
        "2026-11-03": [],
        "2026-11-04": [_mark("2026-11-04T10:00:00Z", "four")],
    })
    got = _decisions(root)
    assert [e["detail"] for e in got] == ["four | Other", "three | Other", "two | Other"]
    assert [e["ts"] for e in got] == ["2026-11-04T10:00:00Z", "2026-11-02T11:00:00Z", "2026-11-02T10:00:00Z"]


def test_plain_journal_lines_are_not_parsed(tmp_path, monkeypatch):
    days = {f"2026-11-{d:02d}": [_mark(f"2026-11-{d:02d}T10:00:00Z", f"d{d}")] for d in range(1, 6)}
    root = _journal(tmp_path, days)

    parsed = []

    def counting_loads(text, *a, **kw):
        parsed.append(text)
        return json.loads(text, *a, **kw)
    monkeypatch.setattr(mission_events, "json", SimpleNamespace(
        loads=counting_loads, JSONDecodeError=json.JSONDecodeError))

    got = _decisions(root)
    assert [e["detail"] for e in got] == ["d5 | Other", "d4 | Other", "d3 | Other"]
    assert len(parsed) <= 10, f"{len(parsed)} lines parsed for three decisions out of {5 * (PLAIN_PER_DAY + 1)}"


def test_a_newer_row_without_a_timestamp_does_not_hide_older_dated_ones(tmp_path):
    undated = json.dumps({"role": "assistant", "content": "[[options: undated | Other]]"})
    root = _journal(tmp_path, {
        "2026-11-01": [_mark("2026-11-01T10:00:00Z", "one")],
        "2026-11-02": [_mark("2026-11-02T10:00:00Z", "two")],
        "2026-11-03": [_mark("2026-11-03T10:00:00Z", "three")],
        "2026-11-04": [undated],
    })
    assert [e["detail"] for e in _decisions(root)] == ["three | Other", "two | Other", "one | Other"]
