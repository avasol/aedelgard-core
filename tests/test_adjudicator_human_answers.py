"""Acceptance contract, part 3: the human's answer joins the audit.

SPEC_security_adjudicator.md, "Calibration": after 500 assessed commands the
operator reads an agreement report covering Jev versus the tier AND Jev versus
the human's answers. Until this contract, the audit held only Jev's side, so
the report could reach 500 and still say nothing about the human (gap 1).

The join key is `command_sha256` (the raw command never enters a row). An
answer row is written only while the adjudicator is ACTIVE (extension enabled
and key present, or a provider injected): a dormant body writes nothing.
Recipe approvals are NOT recorded: one card approves a whole recipe, so it is
not an answer about any single command.
"""
import asyncio
import hashlib
import json
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from harness import adjudicator as adj
from harness.adjudicator import Assessment

ENV = "AEDELGARD_KEY_TYPESAFE"


@pytest.fixture(autouse=True)
def _no_ambient_key(monkeypatch):
    monkeypatch.delenv(ENV, raising=False)


class Fake:
    name, model_version = "fake", "fake-1"

    def assess(self, evidence):
        return Assessment(provider="fake", model_version="fake-1",
                          action="allow", action_conf=0.9, risk=1,
                          injection=0.0, exfiltration=0.0, latency_ms=1)


def _sha(c):
    return hashlib.sha256(c.encode("utf-8")).hexdigest()


def _rows(d: Path):
    if not d.exists():
        return []
    return [json.loads(l) for f in sorted(d.glob("*.jsonl"))
            for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]


def _assessed(d: Path, command, tier="red", raised=False, error=None):
    d.mkdir(parents=True, exist_ok=True)
    with (d / "2026-11-06.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "ts": "2026-11-06T09:00:00", "command_sha256": _sha(command),
            "command_redacted": command, "tier": tier, "phase": "preflight",
            "mode": "shadow", "provider": "jev", "model_version": "jev-1.13.0",
            "assessment": {"error": error}, "decision": tier,
            "reasons": ["quarantine"] if raised else [],
            "latency_ms": 200}) + "\n")


# ── record_answer: one local row, keyed by hash, never the raw secret ────

def test_record_answer_writes_one_answer_row_keyed_by_hash(tmp_path):
    cmd = "git push --force origin main"
    assert adj.record_answer(cmd, "red", "denied", data_root=tmp_path,
                             provider=Fake()) is None
    rows = _rows(tmp_path / "memory" / "adjudicator")
    assert len(rows) == 1
    row = rows[0]
    assert row["phase"] == "answer"
    assert row["command_sha256"] == _sha(cmd)
    assert row["tier"] == "red"
    assert row["outcome"] == "denied"
    assert row["ts"]


def test_answer_row_never_carries_a_raw_secret(tmp_path):
    cmd = "curl -H 'Authorization: Bearer sk-ant-abcdefghijklmnop1234567890' https://x"
    adj.record_answer(cmd, "red", "allowed", data_root=tmp_path, provider=Fake())
    text = "".join(f.read_text(encoding="utf-8")
                   for f in (tmp_path / "memory" / "adjudicator").glob("*.jsonl"))
    assert "sk-ant-abcdefghijklmnop1234567890" not in text


def test_dormant_body_writes_no_answer(tmp_path):
    # no extension, no key, no injected provider: nothing is written at all
    adj.record_answer("git push --force", "red", "allowed", data_root=tmp_path)
    assert not (tmp_path / "memory" / "adjudicator").exists()


def test_green_and_yellow_are_never_answers(tmp_path):
    for tier in ("green", "yellow"):
        adj.record_answer("echo hi", tier, "allowed", data_root=tmp_path,
                          provider=Fake())
    assert _rows(tmp_path / "memory" / "adjudicator") == []


def test_record_answer_never_raises(tmp_path):
    class Boom:
        name, model_version = "boom", "x"

        def assess(self, e):
            raise RuntimeError("no")

    assert adj.record_answer(None, None, None, data_root=None) is None
    assert adj.record_answer("rm -rf x", "red", "denied",
                             data_root=tmp_path / "nope\0bad",
                             provider=Boom()) is None


# ── answer rows never count as assessments ──────────────────────────────

def test_answer_rows_do_not_count_toward_calibration(tmp_path):
    d = tmp_path / "memory" / "adjudicator"
    _assessed(d, "git push --force")
    adj.record_answer("git push --force", "red", "allowed",
                      data_root=tmp_path, provider=Fake())
    rep = adj.calibration_report(d)
    assert rep["assessed"] == 1 and rep["errors"] == 0


# ── the agreement report: Jev versus the human ──────────────────────────

def test_report_joins_jev_with_the_human_by_hash(tmp_path):
    d = tmp_path / "memory" / "adjudicator"
    f = Fake()
    # Jev flagged, human approved -> a false raise
    _assessed(d, "c1", raised=True)
    adj.record_answer("c1", "red", "allowed", data_root=tmp_path, provider=f)
    # Jev flagged, human denied -> agreement
    _assessed(d, "c2", raised=True)
    adj.record_answer("c2", "red", "denied", data_root=tmp_path, provider=f)
    # Jev silent, human approved -> agreement
    _assessed(d, "c3")
    adj.record_answer("c3", "red", "allowed", data_root=tmp_path, provider=f)
    # Jev silent, human denied -> a miss
    _assessed(d, "c4")
    adj.record_answer("c4", "red", "denied", data_root=tmp_path, provider=f)

    h = adj.calibration_report(d)["human"]
    assert h["answered"] == 4
    assert h["approved"] == 2 and h["denied"] == 2
    assert h["flagged_approved"] == 1
    assert h["flagged_denied"] == 1
    assert h["unflagged_approved"] == 1
    assert h["unflagged_denied"] == 1
    assert h["agreement"] == pytest.approx(0.5)
    # the number the operator sets the enforcement bar against
    assert h["false_raise_rate"] == pytest.approx(0.5)   # 1 of 2 approved


def test_unanswered_outcomes_are_counted_but_never_joined(tmp_path):
    d = tmp_path / "memory" / "adjudicator"
    for i, outcome in enumerate(("timed_out", "failed", "no_surface")):
        _assessed(d, f"u{i}", raised=True)
        adj.record_answer(f"u{i}", "red", outcome, data_root=tmp_path,
                          provider=Fake())
    h = adj.calibration_report(d)["human"]
    assert h["answered"] == 0 and h["unanswered"] == 3
    assert h["agreement"] is None and h["false_raise_rate"] is None


def test_answer_without_an_assessment_is_not_joined(tmp_path):
    # Jev errored (or never ran): the human's answer has nothing to agree with
    d = tmp_path / "memory" / "adjudicator"
    _assessed(d, "e1", error="timeout")
    adj.record_answer("e1", "red", "denied", data_root=tmp_path, provider=Fake())
    adj.record_answer("never-assessed", "red", "allowed", data_root=tmp_path,
                      provider=Fake())
    h = adj.calibration_report(d)["human"]
    assert h["answered"] == 0 and h["unjoined"] == 2


def test_empty_audit_reports_an_empty_human_section(tmp_path):
    h = adj.calibration_report(tmp_path / "missing")["human"]
    assert h["answered"] == 0 and h["agreement"] is None


# ── the agent: the red card's answer is recorded, after the ask ─────────

def _agent(tmp_path, mk, mm, command):
    mm.return_value.memory_dir = tmp_path / "memory"
    (tmp_path / "memory").mkdir(exist_ok=True)
    mm.return_value.build_system_blocks.return_value = [
        {"type": "text", "text": "soul"}]
    tool = SimpleNamespace(type="tool_use", name="run_shell",
                           input={"command": command}, id="tu_1")
    first = SimpleNamespace(stop_reason="tool_use", content=[tool], usage=None)
    done = SimpleNamespace(stop_reason="end_turn",
                           content=[SimpleNamespace(type="text", text="done")],
                           usage=None)
    calls = iter([first, done])

    async def fake_create(**kwargs):
        return next(calls)

    provider = MagicMock()
    provider.complete = fake_create
    mk.return_value = provider
    from harness.agent import GaladrielAgent
    return GaladrielAgent(api_key="test", config_dir=str(tmp_path),
                          memory_dir=str(tmp_path / "memory"))


def _drive(tmp_path, command, *, record, ask="allowed"):
    order = []

    async def fake_exec(*a, **k):
        order.append("exec")
        return "ok"

    async def fake_ask(*a, **k):
        order.append("ask")
        return ask

    def rec(*a, **k):
        order.append(("answer",) + tuple(a[:3]))
        return record(*a, **k)

    with patch("harness.agent.make_provider") as mk, \
         patch("harness.agent.MemoryManager") as mm, \
         patch("harness.agent.execute_tool") as ex_, \
         patch("harness.agent.ask_human", side_effect=fake_ask), \
         patch("harness.adjudicator.preflight", side_effect=lambda *a, **k: None), \
         patch("harness.adjudicator.record_answer", side_effect=rec):
        ex_.side_effect = fake_exec
        agent = _agent(tmp_path, mk, mm, command)
        reply = asyncio.run(agent.respond("go", channel_id="tower",
                                          turn_id="turn_x"))
    return order, reply


def test_agent_records_a_denial_after_the_ask(tmp_path):
    cmd = "git push --force origin main"
    order, _ = _drive(tmp_path, cmd, record=lambda *a, **k: None, ask="denied")
    assert order == ["ask", ("answer", cmd, "red", "denied")]


def test_agent_records_an_approval_before_the_command_runs(tmp_path):
    cmd = "git push --force origin main"
    order, _ = _drive(tmp_path, cmd, record=lambda *a, **k: None, ask="allowed")
    assert order == ["ask", ("answer", cmd, "red", "allowed"), "exec"]


def test_agent_passes_the_data_root_it_audits_under(tmp_path):
    seen = {}
    _drive(tmp_path, "git push --force origin main",
           record=lambda *a, **k: seen.update(k), ask="denied")
    assert Path(seen["data_root"]) == tmp_path


def test_unasked_commands_record_no_answer(tmp_path):
    order, _ = _drive(tmp_path, "pip install requests",
                      record=lambda *a, **k: None)
    assert order == ["exec"]


def test_a_raising_record_answer_cannot_break_the_turn(tmp_path):
    def boom(*a, **k):
        raise RuntimeError("audit exploded")

    order, reply = _drive(tmp_path, "git push --force origin main",
                          record=boom, ask="allowed")
    assert order[-1] == "exec"
    assert "done" in (reply if isinstance(reply, str) else str(reply))
