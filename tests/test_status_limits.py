"""Acceptance tests for exposing rollover and spill limits on GET /api/status."""

from __future__ import annotations

from types import SimpleNamespace

from harness import rollover


def _make_stub_agent(tmp_path, caching: str = "automatic", budget: int = 100_000):
    cfg = tmp_path / "config"
    cfg.mkdir(exist_ok=True)
    skills = tmp_path / "skills"
    skills.mkdir(exist_ok=True)
    return SimpleNamespace(
        model="test-model",
        context_window=1_000_000,
        history_token_budget=budget,
        provider=SimpleNamespace(name="test-provider", caching=caching),
        last_usage=None,
        usage_totals={},
        conversations={},
        memory=SimpleNamespace(config_dir=str(cfg), skills_dir=str(skills)),
    )


def _client_with_agent(agent):
    from tower.app import create_tower

    app = create_tower(agent=agent)
    app.config["TESTING"] = True
    return app.test_client()


def test_api_status_exposes_limits_and_report_lines_with_env_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_ROLLOVER_MAX_TOKENS", "80000")
    monkeypatch.setattr(rollover, "MAX_TOKENS", 80_000)
    monkeypatch.setenv("AEDELGARD_SPILL_THRESHOLD", "4500")
    monkeypatch.delenv("AEDELGARD_SPILL", raising=False)

    client = _client_with_agent(_make_stub_agent(tmp_path, caching="automatic", budget=100_000))
    resp = client.get("/api/status")
    assert resp.status_code == 200
    data = resp.get_json()

    assert "report" in data
    assert "limits" in data, f"/api/status must include structured 'limits'; got keys {list(data)}"
    limits = data["limits"]
    assert limits["history_token_budget"] == 100_000
    assert limits["rollover_max_tokens"] == 80_000
    assert limits["rollover_min_tokens"] == rollover.MIN_TOKENS
    assert limits["spill_threshold_chars"] == 4500

    report = data["report"]
    assert "80,000" in report and "rollover" in report.lower()
    assert "4,500" in report and "spill" in report.lower()


def test_api_status_limits_reflect_cold_only_rollover_and_cached_spill_default(tmp_path, monkeypatch):
    monkeypatch.delenv("AEDELGARD_ROLLOVER_MAX_TOKENS", raising=False)
    monkeypatch.delenv("AEDELGARD_SPILL_THRESHOLD", raising=False)
    monkeypatch.delenv("AEDELGARD_SPILL", raising=False)

    client = _client_with_agent(_make_stub_agent(tmp_path, caching="automatic", budget=150_000))
    resp = client.get("/api/status")
    assert resp.status_code == 200
    data = resp.get_json()
    limits = data["limits"]

    assert limits["history_token_budget"] == 150_000
    assert limits["rollover_max_tokens"] == 0
    assert limits["rollover_min_tokens"] == rollover.MIN_TOKENS
    assert limits["spill_threshold_chars"] == 15_000


def test_api_status_limits_reflect_spill_disabled(tmp_path, monkeypatch):
    monkeypatch.delenv("AEDELGARD_ROLLOVER_MAX_TOKENS", raising=False)
    monkeypatch.setenv("AEDELGARD_SPILL", "0")

    client = _client_with_agent(_make_stub_agent(tmp_path, caching="none", budget=80_000))
    resp = client.get("/api/status")
    assert resp.status_code == 200
    limits = resp.get_json()["limits"]
    assert limits["spill_threshold_chars"] is None
