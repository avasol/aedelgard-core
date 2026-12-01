"""Acceptance tests for POST /api/scheduler/job."""
from __future__ import annotations

from flask import Flask

from tower.app_controls import register_scheduler


class _FakeScheduler:
    def __init__(self):
        self.calls = []

    def enqueue_job(self, prompt, *, job=None, wait_idle=True):
        self.calls.append({"prompt": prompt, "job": job, "wait_idle": wait_idle})
        return {
            "queued": True,
            "depth": len(self.calls),
            "job": job,
            "wait_idle": wait_idle,
        }

    def get_status(self):
        return {"running": True}


def _make_client(scheduler):
    app = Flask(__name__)
    register_scheduler(app, scheduler)
    return app.test_client()


def test_api_scheduler_job_enqueues_with_defaults():
    sched = _FakeScheduler()
    client = _make_client(sched)

    resp = client.post(
        "/api/scheduler/job",
        json={"prompt": "Build #42 succeeded.", "job": "build-42"},
    )
    assert resp.status_code == 202
    body = resp.get_json()
    assert body["ok"] is True
    assert body["queued"] is True
    assert body["event"] == "job"
    assert body["depth"] == 1
    assert body["job"] == "build-42"
    assert body["wait_idle"] is True
    assert sched.calls == [
        {"prompt": "Build #42 succeeded.", "job": "build-42", "wait_idle": True}
    ]


def test_api_scheduler_job_forwards_wait_idle_false():
    sched = _FakeScheduler()
    client = _make_client(sched)

    resp = client.post(
        "/api/scheduler/job",
        json={"prompt": "Urgent job report", "wait_idle": False},
    )
    assert resp.status_code == 202
    assert sched.calls == [
        {"prompt": "Urgent job report", "job": None, "wait_idle": False}
    ]


def test_api_scheduler_job_rejects_missing_or_blank_prompt():
    sched = _FakeScheduler()
    client = _make_client(sched)

    for payload in ({}, {"prompt": ""}, {"prompt": "   "}):
        resp = client.post("/api/scheduler/job", json=payload)
        assert resp.status_code == 400
    assert sched.calls == []


def test_api_scheduler_job_returns_503_without_scheduler():
    client = _make_client(None)
    resp = client.post("/api/scheduler/job", json={"prompt": "Build done"})
    assert resp.status_code == 503
