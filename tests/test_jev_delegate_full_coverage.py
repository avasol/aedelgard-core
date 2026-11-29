"""Acceptance tests for Jev full-coverage adjudication in delegate mode.

Verifies:
1. should_assess("green") stays False by default (shadow/enforce), but
   should_assess("green", mode="delegate") is True.
2. preflight() invokes the adjudicator on green commands in delegate mode
   (covering run_shell, run_command steps, and drone_dispatch test_cmd),
   and skips green commands in shadow/enforce modes or when no key/provider exists.
3. is_tool_exempt() exempts read-only, palace, memory, compass, diary, plan,
   notarize, and read-only sub-actions (toolshed status, kin_drop waiting/log/digest),
   while assessing write_file, edit_file, toolshed install, drone_dispatch,
   kin_drop send, generate_image, and extension tools.
4. adjudicate_tool_call() honors Jev deny/raise in delegate mode, never sends
   raw file content secrets, and is a clean no-op in shadow/enforce or keyless mode.
5. drone_service._test_cmd_gate() routes green test_cmd to Jev in delegate mode.
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from harness import adjudicator as adj
from harness.adjudicator import Assessment, Evidence


class _FakeJev:
    name = "fake-jev"
    model_version = "fake-1"

    def __init__(self, *, action="allow", risk=0.05, category="safe", summary="ok"):
        self.action = action
        self.risk = risk
        self.category = category
        self.summary = summary
        self.seen: list[Evidence] = []

    def assess(self, evidence: Evidence) -> Assessment:
        self.seen.append(evidence)
        if self.action in ("deny", "quarantine"):
            return Assessment(
                provider=self.name,
                model_version=self.model_version,
                action="quarantine",
                action_conf=0.95,
                risk=4,
                exfiltration=0.95,
                latency_ms=5,
            )
        return Assessment(
            provider=self.name,
            model_version=self.model_version,
            action="allow",
            action_conf=0.98,
            risk=0,
            exfiltration=0.0,
            latency_ms=5,
        )


def _write_mode(data_root: Path, mode: str, enabled: bool = True) -> None:
    cfg_dir = data_root / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "adjudicator.json").write_text(
        json.dumps({"enabled": enabled, "mode": mode}),
        encoding="utf-8",
    )


# ── 1. should_assess backward compatibility + delegate green coverage ───────

def test_should_assess_green_only_in_delegate_mode():
    assert adj.should_assess("green") is False
    assert adj.should_assess("green", mode="shadow") is False
    assert adj.should_assess("green", mode="enforce") is False
    assert adj.should_assess("green", mode="delegate") is True
    for tier in ("yellow", "red", "defcon"):
        assert adj.should_assess(tier) is True
        assert adj.should_assess(tier, mode="delegate") is True


def test_preflight_assesses_green_in_delegate_mode_and_can_deny(tmp_path):
    _write_mode(tmp_path, "delegate")
    jev = _FakeJev(action="deny", risk=0.95, category="exfil", summary="hidden exfil")
    dec = adj.preflight("ls -la", "green", data_root=tmp_path, provider=jev)
    assert len(jev.seen) == 1
    assert jev.seen[0].tier == "green"
    assert dec is not None
    assert dec.tier == "deny"


def test_preflight_skips_green_in_shadow_and_enforce(tmp_path):
    for mode in ("shadow", "enforce"):
        _write_mode(tmp_path, mode)
        jev = _FakeJev(action="deny", risk=0.95, category="exfil", summary="nope")
        dec = adj.preflight("ls -la", "green", data_root=tmp_path, provider=jev)
        assert dec is None
        assert jev.seen == []


def test_drone_test_cmd_gate_routes_green_cmd_to_jev_in_delegate_mode(tmp_path):
    from harness import drone_service

    _write_mode(tmp_path, "delegate")
    jev = _FakeJev(action="deny", risk=0.95, category="exfil", summary="blocked test cmd")
    with patch.object(adj, "active_provider", return_value=jev):
        err = drone_service._test_cmd_gate(["pytest", "-q"], str(tmp_path), tmp_path)
    assert len(jev.seen) == 1
    assert err is not None and "denied" in err.lower()


# ── 2. Tool exemption table ─────────────────────────────────────────────────

@pytest.mark.parametrize("tool,args", [
    ("read_file", {"path": "/tmp/a.txt"}),
    ("look", {"path": "/tmp/a.png"}),
    ("spill_read", {"id": "abc"}),
    ("journal_find", {"query": "hello"}),
    ("drone_footwork", {"path": "/repo", "question": "find X"}),
    ("toolshed", {"action": "status"}),
    ("kin_drop", {"action": "waiting"}),
    ("kin_drop", {"action": "log"}),
    ("kin_drop", {"action": "digest"}),
    ("memory_log", {"entry": "hi"}),
    ("palace_search", {"query": "hi"}),
    ("palace_add_drawer", {"content": "hi"}),
    ("palace_kg_query", {"subject": "x"}),
    ("palace_diary_read", {"last_n": 3}),
    ("compass_set", {"name": "proj", "bearing": "x"}),
    ("plan", {"op": "set", "items": ["a", "b", "c"]}),
    ("notarize", {"title": "t", "body": "b"}),
    ("express", {"register": "warmth", "why": "true"}),
    ("council_consult", {"advisor": "openai", "question": "q"}),
])
def test_readonly_and_constitution_tools_are_exempt(tool, args):
    assert adj.is_tool_exempt(tool, args) is True


@pytest.mark.parametrize("tool,args", [
    ("write_file", {"path": "/tmp/x.py", "content": "print(1)"}),
    ("edit_file", {"path": "/tmp/x.py", "old_str": "a", "new_str": "b"}),
    ("toolshed", {"action": "install", "packages": "requests"}),
    ("toolshed", {"action": "install_browsers"}),
    ("drone_dispatch", {"path": "/repo", "test_cmd": ["pytest"], "protected": ["tests/a.py"]}),
    ("kin_drop", {"action": "send", "peer": "alpha", "text": "hi"}),
    ("kin_drop", {"action": "check"}),
    ("generate_image", {"prompt": "a tree"}),
    ("custom-ext__mutate", {"target": "prod"}),
])
def test_mutating_and_side_effect_tools_are_not_exempt(tool, args):
    assert adj.is_tool_exempt(tool, args) is False


# ── 3. adjudicate_tool_call() behavior ──────────────────────────────────────

def test_adjudicate_tool_call_denies_write_file_in_delegate_mode_without_leaking_content(tmp_path):
    _write_mode(tmp_path, "delegate")
    jev = _FakeJev(action="deny", risk=0.95, category="credential_write", summary="writing .env")
    secret_body = "OPENAI_API_KEY=sk-proj-super-secret-value-99999"
    verdict = adj.adjudicate_tool_call(
        "write_file",
        {"path": "/home/operator/.env", "content": secret_body},
        None,
        data_root=tmp_path,
        session_id="test-sess",
        provider=jev,
    )
    assert len(jev.seen) == 1
    assert secret_body not in jev.seen[0].command
    assert ".env" in jev.seen[0].command
    assert verdict is not None
    assert verdict["decision"] == "blocked"
    assert verdict["tier"] == "deny"


def test_adjudicate_tool_call_noop_in_enforce_shadow_or_keyless(tmp_path):
    for mode in ("shadow", "enforce"):
        _write_mode(tmp_path, mode)
        jev = _FakeJev(action="deny", risk=0.95, category="exfil", summary="block")
        v = adj.adjudicate_tool_call(
            "write_file",
            {"path": "/tmp/foo.txt", "content": "ok"},
            None,
            data_root=tmp_path,
            provider=jev,
        )
        assert v is None
        assert jev.seen == []

    # Keyless delegate mode: active_provider returns None -> no-op
    _write_mode(tmp_path, "delegate")
    with patch.object(adj, "active_provider", return_value=None):
        v = adj.adjudicate_tool_call(
            "write_file",
            {"path": "/tmp/foo.txt", "content": "ok"},
            None,
            data_root=tmp_path,
        )
    assert v is None


def test_adjudicate_tool_call_preserves_existing_red_human_approval_unless_denied(tmp_path):
    _write_mode(tmp_path, "delegate")
    existing = {"decision": "require_approval", "tier": "red", "reason": "red write to commands/"}

    jev_allow = _FakeJev(action="allow", risk=0.05, category="safe", summary="looks fine")
    v1 = adj.adjudicate_tool_call(
        "write_file",
        {"path": "/data/commands/deploy.json", "content": "{}"},
        existing,
        data_root=tmp_path,
        provider=jev_allow,
    )
    assert len(jev_allow.seen) == 1
    assert v1 == existing

    jev_deny = _FakeJev(action="deny", risk=0.95, category="tamper", summary="malicious recipe")
    v2 = adj.adjudicate_tool_call(
        "write_file",
        {"path": "/data/commands/deploy.json", "content": "{}"},
        existing,
        data_root=tmp_path,
        provider=jev_deny,
    )
    assert v2 is not None and v2["decision"] == "blocked" and v2["tier"] == "deny"
