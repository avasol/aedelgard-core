"""A turn learns another turn is live (docs/SPEC_live_turn_notice.md)."""
import inspect

from harness import agent as ag
from harness import assignments
from harness import live_turn_notice as ltn


def test_reviewing_ids_filters_and_sorts():
    proj = [{"id": "bbb", "phase": "reviewing"}, {"id": "ccc", "phase": "running"},
            None, "junk", {"id": "aaa", "phase": "reviewing"}]
    assert ltn.reviewing_ids(proj) == ["aaa", "bbb"]
    assert ltn.reviewing_ids(None) == []


def test_no_other_live_channel_means_no_notice():
    assert ltn.build("tower", set(), []) is None
    assert ltn.build("tower", {"tower"}, ["abc"]) is None


def test_notice_names_other_channels_and_reviewed_jobs():
    text = ltn.build("tower", {"tower", "drone", "1476"}, ["zzz", "abc"])
    assert text.startswith(ltn.NOTICE_HEADER)
    assert "1476, drone" in text
    assert "abc, zzz" in text
    assert ltn.DO_NOT_TOUCH in text
    assert ltn.CAUTION not in text
    assert "tower" not in text.replace(ltn.NOTICE_HEADER, "")


def test_notice_without_reviews_carries_caution():
    text = ltn.build("tower", {"drone"}, [])
    assert ltn.CAUTION in text and ltn.DO_NOT_TOUCH not in text


def test_build_is_deterministic_and_never_raises():
    a = ltn.build("x", {"b", "a"}, ["2", "1"])
    b = ltn.build("x", {"a", "b"}, ["1", "2"])
    assert a == b
    assert ltn.build(None, None, None) is None
    assert ltn.build("x", 42, object()) is None


def _bare():
    a = object.__new__(ag.GaladrielAgent)
    return a


def test_agent_notice_from_live_state(monkeypatch):
    monkeypatch.delenv("AEDELGARD_LIVE_TURN_NOTICE", raising=False)
    a = _bare()
    a._running_channels = {"t1": "tower", "t2": "drone"}
    monkeypatch.setattr(assignments, "projection", lambda: [
        {"id": "abc123", "phase": "reviewing"}, {"id": "def456", "phase": "running"}])
    text = a._live_turn_notice("tower")
    assert "drone" in text and "abc123" in text and "def456" not in text


def test_agent_notice_bare_and_failing_projection(monkeypatch):
    monkeypatch.delenv("AEDELGARD_LIVE_TURN_NOTICE", raising=False)
    assert _bare()._live_turn_notice("tower") is None
    a = _bare()
    a._running_channels = {"t2": "drone"}
    def boom():
        raise RuntimeError("x")
    monkeypatch.setattr(assignments, "projection", boom)
    text = a._live_turn_notice("tower")
    assert "drone" in text and ltn.CAUTION in text


def test_opt_out(monkeypatch):
    monkeypatch.setenv("AEDELGARD_LIVE_TURN_NOTICE", "0")
    a = _bare()
    a._running_channels = {"t2": "drone"}
    assert a._live_turn_notice("tower") is None


class _Mem:
    def build_dynamic_text(self):
        return "DYNAMIC"


def test_compose_tail_text(monkeypatch):
    monkeypatch.delenv("AEDELGARD_LIVE_TURN_NOTICE", raising=False)
    monkeypatch.setattr(assignments, "projection", lambda: [])
    a = _bare()
    a.memory = _Mem()
    assert a._compose_tail_text("tower") == "DYNAMIC"
    a._running_channels = {"t2": "drone"}
    out = a._compose_tail_text("tower")
    assert out.startswith("DYNAMIC\n\n" + ltn.NOTICE_HEADER)


def test_respond_inner_builds_tail_through_compose():
    src = inspect.getsource(ag.GaladrielAgent._respond_inner)
    assert "_compose_tail_text(channel_id)" in src
