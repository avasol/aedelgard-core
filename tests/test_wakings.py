"""THE WAKINGS (harness/wakings.py): one line per boot in <data dir>/wakings.jsonl,
so the Status page can say how often the Body restarted. Never fatal."""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import wakings  # noqa: E402


def _rows(root):
    return [json.loads(l) for l in (root / wakings.NAME).read_text(encoding="utf-8").splitlines()]


def test_a_boot_appends_exactly_one_line(tmp_path):
    wakings.record(tmp_path, version="1.2.3-mind")
    (row,) = _rows(tmp_path)
    assert row["version"] == "1.2.3-mind"
    assert datetime.fromisoformat(row["at"]) <= datetime.now()
    wakings.record(tmp_path)
    assert len(_rows(tmp_path)) == 2


def test_a_record_that_cannot_be_written_never_raises(tmp_path):
    (tmp_path / wakings.NAME).mkdir()                    # a folder where the file should be
    wakings.record(tmp_path)
    wakings.record(tmp_path / "nowhere" / "deeper")
    wakings.record(None)
    assert wakings.since(tmp_path) == 0 and wakings.since(None) == 0


def test_since_counts_the_boots_of_the_last_seven_days_and_skips_junk(tmp_path):
    now = datetime(2026, 11, 27, 12, 0, 0)
    lines = [json.dumps({"at": (now - timedelta(days=d)).isoformat(timespec="seconds")}) for d in (30, 8, 6, 2, 0)]
    lines[2:2] = ["{not json", json.dumps(["a", "list"]), json.dumps({"at": "yesterday"}), json.dumps({})]
    (tmp_path / wakings.NAME).write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert wakings.since(tmp_path, now=now) == 3
    assert wakings.since(tmp_path, days=1, now=now) == 1
    assert wakings.since(tmp_path / "nowhere") == 0


def test_boot_records_the_waking_and_cannot_be_stopped_by_it():
    boot = (ROOT / "harness" / "boot.py").read_text(encoding="utf-8")
    assert "wakings.record(" in boot
    body = (ROOT / "harness" / "wakings.py").read_text(encoding="utf-8")
    assert body.split("def record", 1)[1].split("\ndef ", 1)[0].count("except Exception") == 1
