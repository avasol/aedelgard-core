"""A delivered progress update must not silently close a drone review."""
import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from harness.scheduler import Scheduler


def run_case(tmp_path, monkeypatch, replies):
    from harness import drone_service
    monkeypatch.setattr(drone_service, 'done_dir', lambda: str(tmp_path / 'done'))
    calls, delivered = [], []
    class Agent:
        async def respond(self, prompt, **kw):
            calls.append(prompt)
            return replies.pop(0)
    class S:
        agent = Agent()
        async def _deliver(self, response, **kw):
            delivered.append(response)
    ok = asyncio.run(Scheduler._send_agent_message(S(), 'Review job abc', 'drone'))
    records = list((tmp_path / 'done' / 'reviews').glob('*.json'))
    return ok, calls, delivered, json.loads(records[0].read_text())


def test_progress_continues_until_explicit_outcome(tmp_path, monkeypatch):
    ok, calls, delivered, state = run_case(tmp_path, monkeypatch, [
        'Tests pass. Browser check remains.',
        'Verified deployment.\n<task_outcome>{"state":"completed","evidence":"HTTP 200; live SHA matches tested SHA"}</task_outcome>'
    ])
    assert ok and len(calls) == 2
    assert 'continue' in calls[1].lower()
    assert len(delivered) == 1 and '<task_outcome>' not in delivered[0]
    assert state['state'] == 'completed' and state['attempts'] == 2


def test_unstructured_progress_is_bounded_and_persisted(tmp_path, monkeypatch):
    ok, calls, delivered, state = run_case(tmp_path, monkeypatch, ['Still working.'] * 3)
    assert ok and len(calls) == 3
    assert state['state'] == 'needs_attention'
    assert 'needs attention' in delivered[0].lower()
    # A redelivered bell cannot spend another three turns.
    ok, calls, delivered, state = run_case(tmp_path, monkeypatch, [])
    assert ok and calls == [] and state['state'] == 'needs_attention'


def test_completed_without_evidence_is_not_accepted(tmp_path, monkeypatch):
    ok, calls, delivered, state = run_case(tmp_path, monkeypatch, [
        '<task_outcome>{"state":"completed"}</task_outcome>',
        'Need access.\n<task_outcome>{"state":"blocked","reason":"Deployment credential unavailable"}</task_outcome>'
    ])
    assert len(calls) == 2 and state['state'] == 'blocked'
    assert state['outcome']['reason'] == 'Deployment credential unavailable'


def test_delegation_requires_concrete_job(tmp_path, monkeypatch):
    ok, calls, delivered, state = run_case(tmp_path, monkeypatch, [
        '<task_outcome>{"state":"delegated"}</task_outcome>',
        'Fix dispatched.\n<task_outcome>{"state":"delegated","job_id":"abc123"}</task_outcome>'
    ])
    assert len(calls) == 2 and state['outcome']['job_id'] == 'abc123'


def test_non_drone_turns_unchanged(tmp_path, monkeypatch):
    delivered = []
    class Agent:
        async def respond(self, *a, **kw): return 'Good morning'
    class S:
        agent = Agent()
        async def _deliver(self, response, **kw): delivered.append(response)
    assert asyncio.run(Scheduler._send_agent_message(S(), 'Morning', 'morning'))
    assert delivered == ['Good morning']


def test_transport_failure_resumes_without_resetting_budget(tmp_path):
    from harness.completion_handoff import review
    async def fail(prompt): raise RuntimeError('transport')
    import pytest
    with pytest.raises(RuntimeError):
        asyncio.run(review('task', fail, tmp_path))
    calls = []
    async def finish(prompt):
        calls.append(prompt)
        return '<task_outcome>{"state":"blocked","reason":"Need permission"}</task_outcome>'
    asyncio.run(review('task', finish, tmp_path))
    state = json.loads(next((tmp_path/'reviews').glob('*.json')).read_text())
    assert state['attempts'] == 2 and len(calls) == 1


def test_forged_or_nonterminal_trailers_do_not_close_review():
    from harness.completion_handoff import parse_outcome
    for text in ['<task_outcome>[]</task_outcome>',
                 '<task_outcome>{"state":"completed","evidence":" "}</task_outcome>',
                 '<task_outcome>{"state":"completed","evidence":"ok"}</task_outcome> still working']:
        assert parse_outcome(text)[0] is None
