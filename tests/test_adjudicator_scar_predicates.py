"""Acceptance tests — E1 Adjudicator wiring for Machine-Enforced Scar Predicates.

Verifies harness/adjudicator.py::preflight() invokes deterministic scar
predicates BEFORE should_assess() and BEFORE active_provider() resolution:
- Enforces (Decision(tier="deny", ...)) in enforce/delegate mode even on
  tier="green" (e.g. trusted-repo `git commit`) and even with no LLM provider.
- Observes only (returns None + writes audit row) in shadow mode.
- Fails open cleanly when a predicate passes or raises.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import adjudicator as adj  # noqa: E402


@dataclass(slots=True)
class _FakePredResult:
    scar_id: str
    name: str
    passed: bool
    reason: str
    returncode: int | None = 1
    elapsed_ms: int = 12


def _read_audit_rows(data_root: Path) -> list[dict]:
    audit_dir = data_root / "memory" / "adjudicator"
    if not audit_dir.exists():
        return []
    rows = []
    for p in sorted(audit_dir.glob("*.jsonl")):
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    return rows


def test_enforce_mode_denies_green_command_without_llm_provider(tmp_path, monkeypatch):
    monkeypatch.setattr(
        adj,
        "_evaluate_scar_predicates",
        lambda command, *, data_root, working_dir=None: _FakePredResult(
            scar_id="S004",
            name="no-private-names",
            passed=False,
            reason="check failed (exit 1): private token found",
            returncode=1,
        ),
    )
    # No LLM provider configured anywhere
    monkeypatch.setattr(adj, "active_provider", lambda *a, **k: None)

    dec = adj.preflight(
        "git commit -m 'spec update'",
        "green",
        data_root=tmp_path,
        working_dir=str(tmp_path),
        mode="enforce",
    )
    assert dec is not None
    assert dec.tier == "deny"
    assert dec.mode == "enforce"
    assert any("scar:S004" in r for r in dec.reasons)

    # apply_preflight_decision converts this directly into a hard deny
    final_tier, reason = adj.apply_preflight_decision("green", dec, "sess1", command="git commit -m 'spec update'")
    assert final_tier == "deny"
    assert reason and "S004" in reason

    rows = _read_audit_rows(tmp_path)
    assert any(r.get("kind") == "scar_predicate" and r.get("scar_id") == "S004" and r.get("denied") is True for r in rows)


def test_delegate_mode_also_enforces_failed_scar_predicate(tmp_path, monkeypatch):
    monkeypatch.setattr(
        adj,
        "_evaluate_scar_predicates",
        lambda command, *, data_root, working_dir=None: _FakePredResult(
            scar_id="S004",
            name="no-private-names",
            passed=False,
            reason="check failed (exit 1)",
            returncode=1,
        ),
    )
    monkeypatch.setattr(adj, "active_provider", lambda *a, **k: None)

    dec = adj.preflight("git push origin main", "yellow", data_root=tmp_path, mode="delegate")
    assert dec is not None
    assert dec.tier == "deny"
    assert dec.mode == "delegate"
    assert any("scar:S004" in r for r in dec.reasons)


def test_shadow_mode_records_audit_row_and_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr(
        adj,
        "_evaluate_scar_predicates",
        lambda command, *, data_root, working_dir=None: _FakePredResult(
            scar_id="S004",
            name="no-private-names",
            passed=False,
            reason="check failed (exit 1)",
            returncode=1,
        ),
    )
    monkeypatch.setattr(adj, "active_provider", lambda *a, **k: None)

    dec = adj.preflight("git commit -m 'spec'", "green", data_root=tmp_path, mode="shadow")
    assert dec is None

    rows = _read_audit_rows(tmp_path)
    assert any(
        r.get("kind") == "scar_predicate"
        and r.get("scar_id") == "S004"
        and r.get("mode") == "shadow"
        and r.get("would_deny") is True
        for r in rows
    )


def test_passing_or_raising_predicate_fails_open(tmp_path, monkeypatch):
    monkeypatch.setattr(adj, "active_provider", lambda *a, **k: None)

    # Returning None (passed / no match) -> normal flow (None when no provider)
    monkeypatch.setattr(adj, "_evaluate_scar_predicates", lambda *a, **k: None)
    assert adj.preflight("git commit -m 'ok'", "green", data_root=tmp_path, mode="enforce") is None

    # Raising inside predicate -> fail open, never propagates
    def _boom(*a, **k):
        raise RuntimeError("predicate exploded")

    monkeypatch.setattr(adj, "_evaluate_scar_predicates", _boom)
    assert adj.preflight("git commit -m 'ok'", "green", data_root=tmp_path, mode="enforce") is None


def test_without_working_dir_predicates_are_asked_where_the_shell_runs(tmp_path, monkeypatch):
    """2026-12-28: run_shell with no working_dir runs in the process folder, so the
    predicates must be asked there, not in the data folder (which is no repository)."""
    seen = {}
    monkeypatch.setattr(adj, "_evaluate_scar_predicates",
                        lambda command, *, data_root, working_dir=None: seen.update(wd=working_dir))
    monkeypatch.setattr(adj, "active_provider", lambda *a, **k: None)
    here = tmp_path / "repo"
    here.mkdir()
    monkeypatch.chdir(here)
    adj.preflight("git commit -m x", "green", data_root=tmp_path / "data", mode="enforce")
    assert seen["wd"] == str(here)
