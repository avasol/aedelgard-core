"""THE TURN ORIGIN (docs/SPEC_turn_origin.md)."""
import inspect
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from harness import agent as ag
from harness import assignments
from harness import compass
from harness import cost_ledger
from harness import inflight
from harness import live_turn_notice as ltn

U = {"input": 10, "cache_read": 20, "cache_write": 3, "output": 4}


def _rows(mem):
    p = Path(mem) / "cost_ledger.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


# ── Part A ────────────────────────────────────────────────────────────────

def test_record_with_origin(tmp_path):
    cost_ledger.record(tmp_path, "m", "anthropic", U, channel="1476", corridor="aedelgard")
    r = _rows(tmp_path)[0]
    assert r["channel"] == "1476" and r["corridor"] == "aedelgard"


def test_record_without_origin_omits_keys(tmp_path):
    cost_ledger.record(tmp_path, "m", "anthropic", U)
    r = _rows(tmp_path)[0]
    assert "channel" not in r and "corridor" not in r


def test_breakdown_groups_and_untagged(tmp_path):
    p = tmp_path / "cost_ledger.jsonl"
    rows = [
        {"ts": "2026-09-30T10:00:00", "model": "m", "provider": "a", **U},
        {"ts": "2026-10-01T10:00:00", "model": "m", "provider": "a", **U,
         "channel": "tower", "corridor": "aedelgard"},
        {"ts": "2026-10-02T10:00:00", "model": "m", "provider": "a", **U,
         "channel": "tower", "corridor": "aedelgard"},
    ]
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\nnot json\n", encoding="utf-8")
    out = cost_ledger.breakdown(tmp_path)
    assert [(g["month"], g["channel"], g["corridor"], g["calls"]) for g in out] == [
        ("2026-09", "untagged", "untagged", 1),
        ("2026-10", "tower", "aedelgard", 2),
    ]
    assert out[1]["cache_read"] == 40 and out[1]["output"] == 8
    assert out[1]["provider"] == "a" and out[1]["model"] == "m"


def test_breakdown_without_ledger_and_never_raises(tmp_path):
    assert cost_ledger.breakdown(tmp_path) == []
    assert cost_ledger.breakdown(None) == []


def _agent(tmp_path):
    a = ag.GaladrielAgent.__new__(ag.GaladrielAgent)
    a.model = "claude-x"
    a.provider = SimpleNamespace(name="anthropic")
    a.memory = SimpleNamespace(memory_dir=tmp_path)
    a.usage_totals = {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0,
                      "calls": 0, "hit_calls": 0}
    return a


def _resp():
    return SimpleNamespace(usage=SimpleNamespace(
        input_tokens=1, cache_read_input_tokens=2, cache_creation_input_tokens=3,
        output_tokens=4), stop_reason="end_turn", content=[])


def test_agent_tags_channel_and_corridor(tmp_path, monkeypatch):
    monkeypatch.setattr(compass, "current", lambda: {"name": "aedelgard"})
    a = _agent(tmp_path)
    a._log_usage(_resp(), channel_id="c9")
    r = _rows(tmp_path)[0]
    assert r["channel"] == "c9" and r["corridor"] == "aedelgard"


def test_agent_drifting_and_failing_compass(tmp_path, monkeypatch):
    monkeypatch.setattr(compass, "current", lambda: None)
    a = _agent(tmp_path)
    a._log_usage(_resp(), channel_id="c9")
    def boom():
        raise RuntimeError("x")
    monkeypatch.setattr(compass, "current", boom)
    a._log_usage(_resp())
    rows = _rows(tmp_path)
    assert len(rows) == 2
    assert "corridor" not in rows[0] and rows[0]["channel"] == "c9"
    assert "corridor" not in rows[1] and "channel" not in rows[1]


def test_respond_inner_passes_channel():
    src = inspect.getsource(ag.GaladrielAgent._respond_inner)
    assert "_log_usage(response, channel_id=channel_id)" in src


# ── Part B ────────────────────────────────────────────────────────────────

def _checkpoint(mem, channel, turn, head="do the thing", steps=3, age_s=30,
                completed=False, reported=False):
    d = inflight._inflight_dir(mem)
    d.mkdir(parents=True, exist_ok=True)
    upd = (datetime.now(timezone.utc) - timedelta(seconds=age_s)).isoformat()
    rec = {"turn": turn, "channel": channel, "started_at": upd, "updated_at": upd,
           "completed": completed, "reported": reported, "user_head": head,
           "steps": [{"n": i + 1, "tool": "run_shell"} for i in range(steps)],
           "note": None}
    (d / f"{channel}_{turn}.json").write_text(json.dumps(rec), encoding="utf-8")
    return rec


def test_interrupted_elsewhere_finds_fresh_cut_off_turn(tmp_path):
    tmp_path = tmp_path / "memory"  # a real memory/ dir: inflight lives in its parent
    tmp_path.mkdir()
    _checkpoint(tmp_path, "1476", "t1", age_s=30)        # cut off 30 s ago: found
    _checkpoint(tmp_path, "wake", "t2", age_s=10)        # current channel: skipped
    _checkpoint(tmp_path, "tower", "t3", age_s=10)       # still live: skipped
    _checkpoint(tmp_path, "drone", "t4", reported=True)  # already reported
    _checkpoint(tmp_path, "old", "t5", age_s=30000)      # too old
    out = inflight.interrupted_elsewhere(tmp_path, "wake", {"tower"})
    assert [r["channel"] for r in out] == ["1476"]
    assert out[0]["_path"].endswith("1476_t1.json")


def test_interrupted_elsewhere_order_and_robust(tmp_path):
    tmp_path = tmp_path / "memory"  # a real memory/ dir: inflight lives in its parent
    tmp_path.mkdir()
    assert inflight.interrupted_elsewhere(tmp_path, "x", set()) == []
    _checkpoint(tmp_path, "b", "t1", age_s=20)
    _checkpoint(tmp_path, "a", "t2", age_s=200)
    (inflight._inflight_dir(tmp_path) / "junk_x.json").write_text("{", encoding="utf-8")
    out = inflight.interrupted_elsewhere(tmp_path, "x", set())
    assert [r["channel"] for r in out] == ["a", "b"]


def test_build_interrupted():
    assert ltn.build_interrupted([]) is None
    assert ltn.build_interrupted(None) is None
    recs = [{"channel": "1476", "user_head": "Release please", "steps": [1, 2],
             "_path": "/p/1476_t.json"}]
    text = ltn.build_interrupted(recs)
    assert text.startswith(ltn.INTERRUPTED_HEADER)
    assert '- channel 1476: "Release please" (2 actions done; trail: /p/1476_t.json)' in text
    assert text.rstrip().endswith(ltn.INTERRUPTED_DUTY)
    assert ltn.build_interrupted(recs) == text


def test_agent_interrupted_notice_marks_reported(tmp_path, monkeypatch):
    tmp_path = tmp_path / "memory"  # a real memory/ dir: inflight lives in its parent
    tmp_path.mkdir()
    monkeypatch.delenv("AEDELGARD_INTERRUPTED_NOTICE", raising=False)
    _checkpoint(tmp_path, "1476", "t1", head="Release please")
    a = object.__new__(ag.GaladrielAgent)
    a.memory = SimpleNamespace(memory_dir=tmp_path)
    a._running_channels = {"me": "wake"}
    text = a._interrupted_notice("wake")
    assert "Release please" in text
    assert a._interrupted_notice("wake") is None  # exactly one turn takes it on
    rec = json.loads((inflight._inflight_dir(tmp_path) / "1476_t1.json").read_text())
    assert rec["reported"] is True


def test_agent_interrupted_notice_bare_and_opt_out(tmp_path, monkeypatch):
    tmp_path = tmp_path / "memory"  # a real memory/ dir: inflight lives in its parent
    tmp_path.mkdir()
    assert object.__new__(ag.GaladrielAgent)._interrupted_notice("wake") is None
    _checkpoint(tmp_path, "1476", "t1")
    a = object.__new__(ag.GaladrielAgent)
    a.memory = SimpleNamespace(memory_dir=tmp_path)
    monkeypatch.setenv("AEDELGARD_INTERRUPTED_NOTICE", "0")
    assert a._interrupted_notice("wake") is None


class _Mem:
    def __init__(self, d):
        self.memory_dir = d

    def build_dynamic_text(self):
        return "DYNAMIC"


def test_compose_tail_appends_interrupted_notice(tmp_path, monkeypatch):
    tmp_path = tmp_path / "memory"  # a real memory/ dir: inflight lives in its parent
    tmp_path.mkdir()
    monkeypatch.delenv("AEDELGARD_INTERRUPTED_NOTICE", raising=False)
    monkeypatch.setattr(assignments, "projection", lambda: [])
    _checkpoint(tmp_path, "1476", "t1", head="Release please")
    a = object.__new__(ag.GaladrielAgent)
    a.memory = _Mem(tmp_path)
    out = a._compose_tail_text("wake")
    assert out.startswith("DYNAMIC\n\n" + ltn.INTERRUPTED_HEADER)


def test_silent_reflection_turn_does_not_consume_interrupted_notice(tmp_path, monkeypatch):
    # I-049: a silent reflection turn must not consume or mark_reported on
    # checkpoints from other channels, so the next user-visible turn still
    # receives the interrupted-turn receipt.
    tmp_path = tmp_path / "memory"
    tmp_path.mkdir()
    monkeypatch.delenv("AEDELGARD_INTERRUPTED_NOTICE", raising=False)
    _checkpoint(tmp_path, "1476", "t1", head="Cut and release")
    a = object.__new__(ag.GaladrielAgent)
    a.memory = SimpleNamespace(memory_dir=tmp_path)
    a._running_channels = {"r": "reflection"}
    assert inflight.interrupted_elsewhere(tmp_path, "reflection", {"reflection"}) == []
    assert a._interrupted_notice("reflection") is None
    rec_after_reflection = json.loads((inflight._inflight_dir(tmp_path) / "1476_t1.json").read_text())
    assert rec_after_reflection.get("reported") is False

    a._running_channels = {"w": "wake"}
    text = a._interrupted_notice("wake")
    assert text is not None and "Cut and release" in text
    rec_after_wake = json.loads((inflight._inflight_dir(tmp_path) / "1476_t1.json").read_text())
    assert rec_after_wake.get("reported") is True


def test_fit_fallback_history_soft_and_hard_and_elide():
    has_tr = lambda m: isinstance(m.get("content"), list)
    h = [
        {"role": "user", "content": "old"},
        {"role": "assistant", "content": "old reply"},
        {"role": "user", "content": "active"},
        {"role": "assistant", "content": [{"type": "tool_use"}]},
        {"role": "user", "content": [{"type": "tool_result"}]},
        {"role": "assistant", "content": [{"type": "tool_use"}]},
        {"role": "user", "content": [{"type": "tool_result"}]},
    ]
    sizes = [100, 100, 10, 50, 50, 50, 50]
    assert inflight.fit_fallback_history(h, sizes, 250, 500, has_tr) == (2, h[2:])
    assert inflight.fit_fallback_history(h, sizes, 150, 250, has_tr) == (2, h[2:])
    assert inflight.fit_fallback_history(h, sizes, 100, 120, has_tr) == (2, [h[2]] + h[5:])
