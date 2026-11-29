"""THE ORGAN WAKES: a drone chosen and qualified mid-life must reach the
mind's tools array on the NEXT call, not at the next restart.

Found 2026-10-14: the agent built its tools list once at boot and rebuilt
it only when the extension generation moved. `/drone use` + qualification
left drone_dispatch hidden until a restart, on every body.

Contract:
  * drone_service.generation() is a cheap token that changes whenever
    drone_state.json changes on disk (any writer: select, record), and is
    None when the service is not configured or the file is absent.
  * GaladrielAgent._current_tools rebuilds when EITHER the extension
    generation OR the drone generation changed, and reuses the same list
    object when neither did.
"""
import os

from harness import agent as ag
from harness import drone_service, drone_setup, ext_runtime


def _fake():
    class _Fake:
        tools = []
        _tools_gen = -1
    return _Fake()


def test_generation_none_when_unconfigured():
    drone_service.configure(None, None)
    assert drone_service.generation() is None


def test_generation_changes_when_state_written(tmp_path):
    drone_service.configure(tmp_path, lambda slot: None)
    try:
        g0 = drone_service.generation()
        store = drone_setup.QualificationStore(
            os.path.join(str(tmp_path), "drone_state.json"))
        store.select("nebius", "model-a")
        g1 = drone_service.generation()
        assert g1 is not None and g1 != g0
        store.record("nebius", "model-a",
                     {"ok": True, "checks": [{"name": "trial", "status": "pass",
                                              "padding": "x" * 50}]})
        g2 = drone_service.generation()
        assert g2 != g1
        assert drone_service.generation() == g2  # stable without a write
    finally:
        drone_service.configure(None, None)


def test_current_tools_rebuilds_when_drone_generation_moves(monkeypatch):
    builds = []

    def fake_build():
        lst = [{"name": f"t{len(builds)}"}]
        builds.append(lst)
        return lst

    gen = {"drone": None}
    monkeypatch.setattr(ag, "_build_cached_tools", fake_build)
    monkeypatch.setattr(ext_runtime, "generation", lambda: 7)
    monkeypatch.setattr(drone_service, "generation", lambda: gen["drone"])

    f = _fake()
    first = ag.GaladrielAgent._current_tools(f)
    assert ag.GaladrielAgent._current_tools(f) is first  # nothing moved
    n = len(builds)

    gen["drone"] = (123, 45)  # /drone use + qualify wrote the state file
    second = ag.GaladrielAgent._current_tools(f)
    assert len(builds) == n + 1 and second is not first
    assert ag.GaladrielAgent._current_tools(f) is second


def test_current_tools_still_rebuilds_on_extension_reload(monkeypatch):
    builds = []
    monkeypatch.setattr(ag, "_build_cached_tools",
                        lambda: builds.append(1) or [{"name": "x"}])
    egen = {"v": 1}
    monkeypatch.setattr(ext_runtime, "generation", lambda: egen["v"])
    monkeypatch.setattr(drone_service, "generation", lambda: None)
    f = _fake()
    ag.GaladrielAgent._current_tools(f)
    n = len(builds)
    egen["v"] = 2
    ag.GaladrielAgent._current_tools(f)
    assert len(builds) == n + 1


def test_drone_generation_failure_never_breaks_tools(monkeypatch):
    def boom():
        raise RuntimeError("disk gone")
    monkeypatch.setattr(ag, "_build_cached_tools", lambda: [{"name": "x"}])
    monkeypatch.setattr(ext_runtime, "generation", lambda: 1)
    monkeypatch.setattr(drone_service, "generation", boom)
    tl = ag.GaladrielAgent._current_tools(_fake())
    assert tl == [{"name": "x"}]
