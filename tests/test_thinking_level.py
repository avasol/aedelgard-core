"""Convoy 7, K1 — the thinking level (docs/SPEC_convoy7.md K1)."""
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

UNKNOWN = {"supported": None, "efforts": {"values": [], "exhaustive": False},
           "endpoints": {}, "source": "unknown"}


def _contract(values, exhaustive=True, supported=True):
    return {"supported": supported, "efforts": {"values": values, "exhaustive": exhaustive},
            "endpoints": {}, "source": "canonical"}


# ── pure ────────────────────────────────────────────────────────────────────

def test_levels_and_budgets():
    from harness import thinking_level as tl
    assert tl.LEVELS == ("off", "low", "medium", "high")
    assert tl.BUDGETS == {"off": 0, "low": 1024, "medium": 4096, "high": 16384}


@pytest.mark.parametrize("level,max_tokens,want", [
    ("off", 32000, 0), ("low", 32000, 1024), ("medium", 32000, 4096),
    ("high", 32000, 16384), ("high", 8192, 7168), ("medium", 4096, 3072),
    ("low", 1500, 1024)])
def test_budget_for(level, max_tokens, want):
    from harness import thinking_level as tl
    assert tl.budget_for(level, max_tokens) == want


def test_budget_for_unknown_level_raises():
    from harness import thinking_level as tl
    with pytest.raises(ValueError):
        tl.budget_for("max", 32000)


@pytest.mark.parametrize("budget,want", [
    (0, "off"), (None, "off"), (-5, "off"), (1024, "low"), (2048, "low"),
    (2049, "medium"), (8192, "medium"), (8193, "high"), (16384, "high")])
def test_level_for(budget, want):
    from harness import thinking_level as tl
    assert tl.level_for(budget) == want


def test_level_matches_openai_effort_mapping():
    from harness import thinking_level as tl
    from harness.providers import OpenAIProvider
    for lvl in ("low", "medium", "high"):
        b = tl.budget_for(lvl, 32000)
        assert OpenAIProvider._effort_from_budget(b) == lvl


def test_offered_unknown_contract_roomy_tokens():
    from harness import thinking_level as tl
    assert tl.offered(UNKNOWN, 32000) == ["off", "low", "medium", "high"]


def test_offered_drops_levels_the_clamp_collapses():
    from harness import thinking_level as tl
    assert tl.offered(UNKNOWN, 8192) == ["off", "low", "medium"]


def test_offered_respects_exhaustive_contract():
    from harness import thinking_level as tl
    assert tl.offered(_contract(["minimal", "low", "high"]), 32000) == ["off", "low", "high"]


def test_offered_unsupported_is_off_only():
    from harness import thinking_level as tl
    assert tl.offered(_contract([], supported=False), 32000) == ["off"]


def test_offered_adaptive_dialect_is_off_auto():
    from harness import thinking_level as tl
    assert tl.offered(UNKNOWN, 32000, dialect="adaptive") == ["off", "auto"]


# ── the endpoint ────────────────────────────────────────────────────────────

def _client(tmp_path, monkeypatch, budget=2048, max_tokens=32000, modes=None,
            contract=None):
    from tower.app import create_tower
    env = tmp_path / "config" / ".env"
    env.parent.mkdir(parents=True, exist_ok=True)
    env.write_text("AGENT_MODEL=claude-opus-5\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_DOTENV", str(env))
    if contract is not None:
        from harness import provider_table
        monkeypatch.setattr(provider_table, "reasoning_for",
                            lambda slot, model, dotenv_path=None: contract)
    a = MagicMock()
    a.model = "claude-opus-5"
    a.provider = SimpleNamespace(name="anthropic", _last_used=None, _rungs=[], _active=0)
    a.thinking_budget = budget
    a.max_tokens = max_tokens
    a._thinking_modes = dict(modes or {})
    a.last_usage = {}
    a.usage_totals = {}
    cfg = tmp_path / "config"
    a.memory.config_dir = str(cfg)
    a.memory.memory_dir = str(tmp_path / "memory")
    app = create_tower(agent=a, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client(), env, a


def test_get_reports_level_and_offered(tmp_path, monkeypatch):
    c, _, _ = _client(tmp_path, monkeypatch, budget=4096, contract=UNKNOWN)
    d = c.get("/api/thinking/level").get_json()
    assert d == {"level": "medium", "budget": 4096,
                 "levels": ["off", "low", "medium", "high"], "source": "unknown"}


def test_get_adaptive_reports_auto(tmp_path, monkeypatch):
    c, _, _ = _client(tmp_path, monkeypatch, budget=4096,
                      modes={"claude-opus-5": "adaptive"}, contract=UNKNOWN)
    d = c.get("/api/thinking/level").get_json()
    assert d["level"] == "auto" and d["levels"] == ["off", "auto"]


def test_get_off(tmp_path, monkeypatch):
    c, _, _ = _client(tmp_path, monkeypatch, budget=0, contract=UNKNOWN)
    assert c.get("/api/thinking/level").get_json()["level"] == "off"


def test_get_never_500s_when_contract_lookup_breaks(tmp_path, monkeypatch):
    from harness import provider_table

    def boom(*a, **kw):
        raise RuntimeError("catalogue gone")
    c, _, _ = _client(tmp_path, monkeypatch, budget=1024)
    monkeypatch.setattr(provider_table, "reasoning_for", boom)
    r = c.get("/api/thinking/level")
    assert r.status_code == 200
    assert r.get_json()["source"] == "unknown"


def test_post_sets_budget_live_and_persists(tmp_path, monkeypatch):
    c, env, a = _client(tmp_path, monkeypatch, budget=0, contract=UNKNOWN)
    d = c.post("/api/thinking/level", json={"level": "high"}).get_json()
    assert d["ok"] is True and d["level"] == "high" and d["budget"] == 16384
    assert a.thinking_budget == 16384
    assert "AGENT_THINKING_BUDGET=16384" in env.read_text(encoding="utf-8")
    assert "note" not in d
    # the old endpoint agrees
    assert c.get("/api/thinking").get_json() == {"on": True}


def test_post_off(tmp_path, monkeypatch):
    c, env, a = _client(tmp_path, monkeypatch, budget=4096, contract=UNKNOWN)
    d = c.post("/api/thinking/level", json={"level": "off"}).get_json()
    assert d["budget"] == 0 and a.thinking_budget == 0
    assert c.get("/api/thinking").get_json() == {"on": False}


def test_post_auto_uses_medium_budget(tmp_path, monkeypatch):
    c, _, a = _client(tmp_path, monkeypatch, budget=0,
                      modes={"claude-opus-5": "adaptive"}, contract=UNKNOWN)
    d = c.post("/api/thinking/level", json={"level": "auto"}).get_json()
    assert d["ok"] is True and a.thinking_budget == 4096


def test_post_not_offered_is_accepted_with_note(tmp_path, monkeypatch):
    c, _, a = _client(tmp_path, monkeypatch, budget=0, max_tokens=8192, contract=UNKNOWN)
    d = c.post("/api/thinking/level", json={"level": "high"}).get_json()
    assert d["ok"] is True and d["note"] == "not offered for this brain"
    assert a.thinking_budget == 7168


@pytest.mark.parametrize("body", [{"level": "max"}, {"level": 3}, {}, {"on": True}])
def test_post_bad_level_is_400(tmp_path, monkeypatch, body):
    c, _, a = _client(tmp_path, monkeypatch, budget=2048, contract=UNKNOWN)
    r = c.post("/api/thinking/level", json=body)
    assert r.status_code == 400 and r.get_json()["ok"] is False
    assert a.thinking_budget == 2048
