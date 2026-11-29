"""PROTECTED — job pulse-core-1 (docs/SPEC_signal_convoy.md §1).

The pulse: one snapshot of the body's state, re-read source by source at each
source's own pace, and a stream that speaks only when something changed."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _pulse(sources, clock=None):
    from harness.pulse import Pulse
    return Pulse(sources, clock=clock or Clock())


def test_first_snapshot_reads_every_source_then_each_at_its_own_pace():
    clock, reads = Clock(), {"activity": 0, "palace": 0}

    def src(name):
        def read():
            reads[name] += 1
            return {"n": reads[name]}
        return read
    p = _pulse({"activity": (src("activity"), 1.0), "palace": (src("palace"), 120.0)}, clock)
    assert p.intervals == {"activity": 1.0, "palace": 120.0}
    assert p.snapshot() == {"activity": {"n": 1}, "palace": {"n": 1}}
    assert p.snapshot() == {"activity": {"n": 1}, "palace": {"n": 1}}       # no time has passed
    clock.t = 1.0
    assert p.snapshot() == {"activity": {"n": 2}, "palace": {"n": 1}}       # only the fast one is due
    clock.t = 121.0
    assert p.snapshot() == {"activity": {"n": 3}, "palace": {"n": 2}}
    assert reads == {"activity": 3, "palace": 2}


def test_a_failing_source_keeps_its_last_value_and_is_named():
    clock, state = Clock(), {"fail": False}

    def flaky():
        if state["fail"]:
            raise RuntimeError("endpoint down")
        return {"ok": True}

    def never():
        raise ValueError("no such thing")
    p = _pulse({"a": (flaky, 1.0), "b": (never, 1.0), "c": (lambda: 7, 1.0)}, clock)
    assert p.snapshot() == {"a": {"ok": True}, "b": None, "c": 7, "_errors": ["b"]}
    state["fail"] = True
    clock.t = 1.0
    assert p.snapshot() == {"a": {"ok": True}, "b": None, "c": 7, "_errors": ["a", "b"]}
    state["fail"] = False
    clock.t = 2.0
    assert p.snapshot()["_errors"] == ["b"]                                 # it recovers
    assert "_errors" not in _pulse({"c": (lambda: 7, 1.0)}).snapshot()      # absent when nothing failed


def test_delta_names_only_what_changed_and_ignores_volatile_fields():
    from harness.pulse import delta
    prev = {"activity": {"busy": False}, "tide": {"now": "10:00:00", "at_work": 1}, "palace": {"q": 5}}
    cur = {"activity": {"busy": True}, "tide": {"now": "10:00:01", "at_work": 1}, "palace": {"q": 5}}
    assert delta(prev, cur) == {"activity": {"busy": True}, "tide": {"now": "10:00:01", "at_work": 1}}
    # a clock inside a source is not news: with it declared volatile the tide is unchanged
    assert delta(prev, cur, volatile={"tide": ("now",)}) == {"activity": {"busy": True}}
    moved = dict(cur, tide={"now": "10:00:02", "at_work": 2})
    assert delta(cur, moved, volatile={"tide": ("now",)}) == {"tide": {"now": "10:00:02", "at_work": 2}}   # sent whole
    assert delta({"a": 1, "_errors": ["a"]}, {"a": 1}) == {"_errors": None}                              # a key that left
    assert delta({}, {"a": 1}) == {"a": 1} and delta({"a": 1}, {"a": 1}) == {}


def test_frames_speak_first_in_full_then_only_on_change():
    from harness.pulse import frames
    clock, values, slept = Clock(), {"activity": "idle", "tide": {"now": 0, "at_work": 0}}, []

    def sleep(s):
        slept.append(s)
        clock.t += s
        values["tide"] = {"now": clock.t, "at_work": values["tide"]["at_work"]}   # a clock that always moves
        if clock.t == 3.0:
            values["activity"] = "working"
    p = _pulse({"activity": (lambda: values["activity"], 1.0), "tide": (lambda: dict(values["tide"]), 1.0)}, clock)
    out = list(frames(p, sleep=sleep, tick=1.0, keepalive=25.0, volatile={"tide": ("now",)}, limit=3))
    assert out[0] == 'data: {"activity":"idle","tide":{"at_work":0,"now":0}}\n\n'      # full, keys sorted, compact
    assert out[1] == 'data: {"activity":"working"}\n\n'                                # the change alone
    assert out[2] == ": ping\n\n"                                                      # then quiet for 25 s
    assert slept[:3] == [1.0, 1.0, 1.0]
    assert clock.t == 28.0                                                             # 3 s to the change + 25 s of quiet
    for frame in out[:2]:
        json.loads(frame[len("data: "):])                                              # each data frame is one JSON object


def test_frames_stop_at_the_limit_and_never_raise_on_a_bad_source():
    from harness.pulse import frames

    def boom():
        raise RuntimeError("down")
    out = list(frames(_pulse({"x": (boom, 1.0)}), sleep=lambda s: None, tick=1.0, limit=1))
    assert out == ['data: {"_errors":["x"],"x":null}\n\n']
