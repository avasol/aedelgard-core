"""Acceptance tests for POST /api/scheduler/wake option forwarding (eager, wait_idle, live)."""

from unittest.mock import MagicMock

from flask import Flask

from tower.app_controls import register_scheduler


def _client():
    app = Flask(__name__)
    sched = MagicMock()
    sched.get_status.return_value = {"pending_wake": "armed"}
    register_scheduler(app, sched)
    return app.test_client(), sched


def test_wake_api_forwards_eager_false_and_wait_idle():
    client, sched = _client()
    resp = client.post("/api/scheduler/wake", json={
        "prompt": "[SYSTEM:WAKE:BUILD] done",
        "live": True,
        "eager": False,
        "wait_idle": True,
    })
    assert resp.status_code == 200
    sched.arm_wake.assert_called_once_with(
        "[SYSTEM:WAKE:BUILD] done",
        live=True,
        eager=False,
        wait_idle=True,
    )


def test_wake_api_forwards_custom_eager_string():
    client, sched = _client()
    resp = client.post("/api/scheduler/wake", json={
        "prompt": "[SYSTEM:WAKE:X] go",
        "eager": "Custom notice.",
        "wait_idle": False,
    })
    assert resp.status_code == 200
    sched.arm_wake.assert_called_once_with(
        "[SYSTEM:WAKE:X] go",
        live=False,
        eager="Custom notice.",
        wait_idle=False,
    )


def test_wake_api_omitted_options_pass_none():
    client, sched = _client()
    resp = client.post("/api/scheduler/wake", json={
        "prompt": "[SYSTEM:WAKE:DEFAULT] resume",
    })
    assert resp.status_code == 200
    sched.arm_wake.assert_called_once_with(
        "[SYSTEM:WAKE:DEFAULT] resume",
        live=False,
        eager=None,
        wait_idle=None,
    )


def test_wake_api_disarm():
    client, sched = _client()
    resp = client.post("/api/scheduler/wake", json={"disarm": True})
    assert resp.status_code == 200
    sched.arm_wake.assert_called_once_with("")
