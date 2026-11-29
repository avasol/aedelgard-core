"""THE TESTIMONY must be byte-stable across boots: BODY.md rides the cached
stable block, so a wall-clock stamp in it rewrote the whole prefix on every
restart. The time of day belongs in the volatile tail (it is already there as
"Current date/time"), never in the stable block.
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness import testimony

_STAMP = re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}")


def test_header_carries_no_wall_clock_stamp(monkeypatch):
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", "v9.9.9")
    text = testimony.compose()
    header = text.split("## The Package")[0]
    assert not _STAMP.search(header), header


def test_compose_is_identical_across_two_calls(monkeypatch):
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", "v9.9.9")
    assert testimony.compose() == testimony.compose()


def test_header_still_says_it_is_rewritten_each_boot(monkeypatch):
    text = testimony.compose()
    assert "Written fresh by the body at every boot" in text
