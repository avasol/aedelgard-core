"""_system_blocks_cached must call build_system_blocks with its real (no-arg) signature,
on both the frozen and unfrozen paths. Found 2026-10-05: it passed query_signals to a
no-arg method — a TypeError the day the path is wired."""
from unittest.mock import MagicMock
from harness.agent import GaladrielAgent


def _agent(frozen):
    a = MagicMock()
    a.memory.build_system_blocks = lambda: [{"type": "text", "text": "x"}]
    a.frozen_prefix = frozen
    a._frozen_system = {}
    a._frozen_prefix_ttl = 60
    return a


def test_unfrozen_path_calls_no_arg_builder():
    assert GaladrielAgent._system_blocks_cached(_agent(False), "c", {"q": 1}) == [{"type": "text", "text": "x"}]


def test_frozen_path_calls_no_arg_builder():
    a = _agent(True)
    assert GaladrielAgent._system_blocks_cached(a, "c", {"q": 1}) == [{"type": "text", "text": "x"}]
    assert GaladrielAgent._system_blocks_cached(a, "c", {"q": 1}) == [{"type": "text", "text": "x"}]
