"""Slice 4: the drone and Aedelsten (docs/SPEC_drone.md §4)."""
import sys

import httpx
import pytest

from harness import commands as cm
from harness import drone_service as ds
from harness import drone_setup
from tests.test_drone_service import Provider, _direct_runner_factory, _proj, shim_runtime

ROW = {"id": "m1", "provider": "openai", "status": "active",
       "cost": {"input_per_1m": 1.0, "output_per_1m": 4.0, "cached_input_per_1m": 0.1}}


@pytest.fixture()
def setup(tmp_path):
    def make(row=ROW, provider=None):
        provider = provider or Provider()
        data = tmp_path / "data"; data.mkdir(exist_ok=True)
        ds.configure(data, lambda s: {"key": "K", "base_url": None}, platform="linux",
                     home=str(tmp_path / "home"), transport=httpx.MockTransport(provider),
                     sandbox_override={"available": True, "kind": "bwrap", "reason": "", "remedy": ""},
                     runner_factory=_direct_runner_factory,
                     catalogue_row=lambda s, m: (dict(row) if row and (s, m) == ("openai", "m1") else None))
        drone_setup.QualificationStore(data / "drone_state.json").select("openai", "m1")
        if sys.platform != "win32":
            shim_runtime(data)
        return data, provider
    yield make
    ds.configure(None, lambda s: None)


# ── 4.2 price ──────────────────────────────────────────────────────────────

def test_price_for_counts_cached_tokens():
    p = ds.price_for(ROW)
    usd = p({"prompt_tokens": 1_000_000, "completion_tokens": 500_000,
             "prompt_tokens_details": {"cached_tokens": 400_000}})
    assert usd == pytest.approx(0.6 * 1.0 + 0.4 * 0.1 + 0.5 * 4.0)
    assert p({}) == 0.0


def test_price_for_cached_falls_back_to_input_rate():
    row = {"cost": {"input_per_1m": 2.0, "output_per_1m": 8.0}}
    usd = ds.price_for(row)({"prompt_tokens": 1_000_000, "completion_tokens": 0,
                             "prompt_tokens_details": {"cached_tokens": 500_000}})
    assert usd == pytest.approx(2.0)


@pytest.mark.parametrize("row", [None, {}, {"cost": {"input_per_1m": 1.0}},
                                 {"cost": {"input_per_1m": 0, "output_per_1m": 1.0}},
                                 {"cost": {"input_per_1m": "x", "output_per_1m": 1.0}}])
def test_price_for_needs_both_rates(row):
    assert ds.price_for(row) is None


def test_dispatch_is_priced_by_aedelsten(setup, tmp_path):
    setup()
    ds.qualify(trial=False)
    out = ds.dispatch({"path": str(_proj(tmp_path)), "task": "x",
                       "test_cmd": [sys.executable, "check_calc.py"], "protected": ["check_calc.py"]})
    assert "Cost: $" in out and "(Aedelsten prices)" in out and "not priced" not in out


def test_unknown_model_stays_unpriced(setup, tmp_path):
    setup(row=None)
    ds.qualify(trial=False)
    out = ds.dispatch({"path": str(_proj(tmp_path)), "task": "x",
                       "test_cmd": [sys.executable, "check_calc.py"], "protected": ["check_calc.py"]})
    assert out.startswith("Drone verdict:") and "not priced" in out


def test_max_usd_caps_money(setup, tmp_path):
    pricey = {**ROW, "cost": {"input_per_1m": 100000.0, "output_per_1m": 100000.0}}
    setup(row=pricey)
    ds.qualify(trial=False)
    out = ds.dispatch({"path": str(_proj(tmp_path)), "task": "x", "max_usd": 0.5,
                       "test_cmd": [sys.executable, "check_calc.py"], "protected": ["check_calc.py"]})
    assert "Stop reason: budget" in out


# ── 4.3 health ─────────────────────────────────────────────────────────────

def test_health_states(setup):
    setup()
    assert ds.health("openai", "m1") == "ok"
    assert ds.health("openai", "nope") == "unknown"
    setup(row={**ROW, "status": "deprecated"})
    assert ds.health("openai", "m1") == "retired"
    setup(row={**ROW, "cost": {}})
    assert ds.health("openai", "m1") == "unpriced"
    assert ds.state()["health"] == "unpriced"


def test_state_health_none_without_selection(tmp_path):
    data = tmp_path / "d"; data.mkdir()
    ds.configure(data, lambda s: None, platform="linux", home=str(tmp_path),
                 sandbox_override={"available": True, "kind": "bwrap", "reason": "", "remedy": ""},
                 catalogue_row=lambda s, m: ROW)
    try:
        assert ds.state()["health"] is None
    finally:
        ds.configure(None, lambda s: None)


def test_retired_drone_refused_before_any_call(setup, tmp_path):
    data, provider = setup()
    ds.qualify(trial=False)
    setup(row={**ROW, "status": "retired"})
    n = len(provider.requests)
    out = ds.dispatch({"path": str(_proj(tmp_path)), "task": "x",
                       "test_cmd": [sys.executable, "check_calc.py"], "protected": ["check_calc.py"]})
    assert "no longer lists m1 as active" in out and "/drone" in out and "verdict" not in out.lower()
    assert len(provider.requests) == n


def test_retired_drone_fails_qualification_without_probes(setup):
    _, provider = setup(row={**ROW, "status": "deprecated"})
    r = ds.qualify(trial=False)
    assert r["ok"] is False and r["failed"] == "retired" and "/drone" in r["remedy"]
    assert provider.requests == []


def test_no_catalogue_row_hook_means_unknown(tmp_path):
    data = tmp_path / "d"; data.mkdir()
    ds.configure(data, lambda s: None, platform="linux", home=str(tmp_path))
    try:
        assert ds.health("openai", "m1") == "unknown"
    finally:
        ds.configure(None, lambda s: None)


# ── 4.4 /drone status, 4.5 /drone setup ────────────────────────────────────

CAT = [{"id": "a1", "provider": "anthropic", "label": "A One", "tier": "fast", "status": "active"},
       {"id": "o1", "provider": "openai", "label": "O One", "tier": "fast", "status": "active"},
       {"id": "o2", "provider": "openai", "label": "O Two", "tier": "fast", "status": "active"},
       {"id": "o3", "provider": "openai", "label": "O Three", "tier": "fast", "status": "active"},
       {"id": "x9", "provider": "xai", "label": "X", "tier": "fast", "status": "active"}]
RANK = [{"provider": "xai", "model_id": "x9"}, {"provider": "openai", "model_id": "o1"},
        {"provider": "anthropic", "model_id": "a1"}, {"provider": "openai", "model_id": "o2"},
        {"provider": "openai", "model_id": "o3"}]


class Ctx:
    def __init__(self, selected=None, qualifies=(), state=None, ranked=RANK):
        self.selected, self.qualifies, self._state, self.ranked = selected, set(qualifies), state, ranked
        self.set_calls, self.qualify_calls = [], []
    def held_providers(self): return ["anthropic", "openai"]
    def catalogue(self): return list(CAT)
    def recommend(self, task, providers, budget_per_1m=None): return list(self.ranked)
    def current_drone(self): return self.selected
    def set_drone(self, p, m): self.set_calls.append((p, m)); self.selected = (p, m)
    def drone_qualify(self):
        self.qualify_calls.append(self.selected)
        ok = self.selected[1] in self.qualifies
        return {"ok": ok, "remedy": "" if ok else f"{self.selected[1]} said no",
                "checks": [{"name": "key_present", "status": "ok"},
                           {"name": "tool_calls", "status": "ok" if ok else "fail"}]}
    def drone_status(self): return {"configured": False, "source": None, "candidates": []}
    def drone_state(self): return self._state


def test_setup_without_selection_qualifies_the_first_ranked_held_model():
    ctx = Ctx(qualifies={"o1"})
    r = cm.run("drone", "setup", ctx)
    assert ctx.set_calls == [("openai", "o1")]
    assert "Qualified: O One (openai), Aedelsten pick." in r["text"]
    assert "✓ key_present" in r["text"]


def test_setup_tries_three_then_gives_up():
    ctx = Ctx(qualifies=set())
    r = cm.run("drone", "setup", ctx)
    assert ctx.set_calls == [("openai", "o1"), ("anthropic", "a1"), ("openai", "o2")]
    for m in ("o1", "a1", "o2"):
        assert f"✗ {m}: {m} said no" in r["text"]
    assert "Not qualified. Choose one with /drone." in r["text"]


def test_setup_falls_through_to_second():
    ctx = Ctx(qualifies={"a1"})
    r = cm.run("drone", "setup", ctx)
    assert ctx.set_calls == [("openai", "o1"), ("anthropic", "a1")]
    assert "Qualified: A One (anthropic), Aedelsten pick." in r["text"]


def test_setup_without_ranking_asks_to_choose():
    ctx = Ctx(ranked=[])
    r = cm.run("drone", "setup", ctx)
    assert "Choose a drone first: /drone" in r["text"] and ctx.set_calls == []


def test_setup_with_retired_selection_picks_anew():
    st = {"selected": {"source": "openai", "model": "old"}, "qualified": True,
          "sandbox": {"available": True}, "health": "retired"}
    ctx = Ctx(selected=("openai", "old"), qualifies={"o1"}, state=st)
    r = cm.run("drone", "setup", ctx)
    assert ctx.set_calls == [("openai", "o1")] and "Aedelsten pick" in r["text"]


def test_setup_with_healthy_selection_qualifies_it():
    st = {"selected": {"source": "openai", "model": "o2"}, "qualified": False,
          "sandbox": {"available": True}, "health": "ok"}
    ctx = Ctx(selected=("openai", "o2"), qualifies={"o2"}, state=st)
    r = cm.run("drone", "setup", ctx)
    assert ctx.set_calls == [] and "Qualified." in r["text"]


def test_status_lines():
    st = {"selected": {"source": "openai", "model": "o2"}, "qualified": True,
          "sandbox": {"available": True, "remedy": ""}, "health": "ok"}
    t = cm.run("drone", "status", Ctx(selected=("openai", "o2"), state=st))["text"]
    assert "Selected: o2 (openai)" in t and "Qualified: yes" in t
    assert "Sandbox: ready" in t and "Aedelsten: ok" in t and "Aedelsten pick" not in t


def test_status_retired_names_the_pick():
    st = {"selected": {"source": "openai", "model": "old"}, "qualified": True,
          "sandbox": {"available": False, "remedy": "install bubblewrap"}, "health": "retired"}
    t = cm.run("drone", "status", Ctx(selected=("openai", "old"), state=st))["text"]
    assert "Aedelsten: retired" in t and "Aedelsten pick: o1 (openai)" in t
    assert "Sandbox: unavailable: install bubblewrap" in t and "Qualified: yes" in t


def test_status_nothing_selected():
    st = {"selected": None, "qualified": False, "sandbox": {"available": True}, "health": None}
    t = cm.run("drone", "status", Ctx(state=st))["text"]
    assert "Selected: none" in t and "Aedelsten pick: o1 (openai)" in t
