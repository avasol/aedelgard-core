"""SPEC_patient_first_launch.md §4: the vault homecoming must not write the
palace while the first-run seed is still writing it in the background."""
import sys
import types
from pathlib import Path

from harness import homecoming


class _Client:
    def __init__(self, order):
        self.order = order

    def meta(self):
        self.order.append("meta")
        return {"exists": False}


def _fake_launcher(order):
    m = types.ModuleType("body_launch")
    m.wait_for_deferred_seed = lambda *a, **k: order.append("wait") or True
    return m


def test_homecoming_waits_for_the_seed_before_touching_the_vault(monkeypatch, tmp_path):
    order = []
    monkeypatch.setitem(sys.modules, "body_launch", _fake_launcher(order))
    homecoming._run(_Client(order), Path(tmp_path))
    assert order == ["wait", "meta"]


def test_source_layout_launcher_is_found_too(monkeypatch, tmp_path):
    order = []
    monkeypatch.delitem(sys.modules, "body_launch", raising=False)
    monkeypatch.setitem(sys.modules, "packaging.common.body_launch", _fake_launcher(order))
    homecoming._run(_Client(order), Path(tmp_path))
    assert order == ["wait", "meta"]


def test_no_launcher_no_wait_no_error(monkeypatch, tmp_path):
    order = []
    monkeypatch.delitem(sys.modules, "body_launch", raising=False)
    monkeypatch.delitem(sys.modules, "packaging.common.body_launch", raising=False)
    homecoming._run(_Client(order), Path(tmp_path))
    assert order == ["meta"]


def test_a_failing_wait_never_stops_the_homecoming(monkeypatch, tmp_path):
    order = []
    m = types.ModuleType("body_launch")

    def boom(*a, **k):
        raise RuntimeError("x")

    m.wait_for_deferred_seed = boom
    monkeypatch.setitem(sys.modules, "body_launch", m)
    homecoming._run(_Client(order), Path(tmp_path))
    assert order == ["meta"]
    assert homecoming.status().get("phase") == "skipped"
