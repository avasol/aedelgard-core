"""Browser verification: Tower approval cards must verify POST /api/approval/<id>
returns resp.ok before settling/folding. On HTTP 403 (e.g. non-loopback caller)
or network failure, the card stays unsettled, re-enables its controls, and shows
an inline error message (.ac-err).
"""
from __future__ import annotations

import json

from _fidelity import DRONE, LEVEL, MODEL
from _tower_page import open_page

INIT = (
    "window.streams=[];window.EventSource=class{constructor(u){this.url=u;this.readyState=1;"
    "streams.push(this);}close(){this.readyState=2;}};"
    "EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;"
)


def _api(pending: list[dict]) -> dict:
    return {
        "/api/history": {"history": []},
        "/api/model": MODEL,
        "/api/drone": DRONE,
        "/api/drone/tide": {"at_work": 0, "stalled": 0, "groups": []},
        "/api/thinking/level": LEVEL,
        "/api/thinking": {"on": True},
        "/api/chat/active": {"alive": False},
        "/api/approvals": {"pending": pending, "closed": []},
        "/api/cascade/summary": {"counts": {}},
        "/api/activity": {
            "brain_busy": False,
            "active_channels": [],
            "background": [],
            "drone_running": 0,
            "drone_waiting": 0,
            "pending_wake": False,
            "heartbeat": {"enabled": False},
            "next_action": {"state": "ready", "owner": "none", "counts": {}},
        },
        "/api/readiness": {"ready": True, "summary": "memory, dreams, tools and disk ready"},
        "/api/palace-stats": {
            "drawers": 1200,
            "kg_active": 40,
            "queue_pending": 0,
            "queue_error": "",
        },
        "/api/compass": {"active": None},
        "/api/whatsnew/log": {"entries": []},
        "/api/first-run": {"due": False},
        "/api/status/summary": {"ok": True},
    }


def test_approval_403_does_not_settle_and_surfaces_error():
    pending = [
        {
            "approval_id": "ap_403_1",
            "tier": "red",
            "command": "rm -rf /tmp/example-dir",
            "reason": "destructive command",
            "timeout_minutes": 30,
        }
    ]

    def run(page):
        page.route(
            "**/api/approval/ap_403_1",
            lambda route: route.fulfill(
                status=403,
                content_type="application/json",
                body=json.dumps({"error": "Approvals are given on this machine only."}),
            ),
        )
        page.wait_for_selector(".approval-card .ac-allow")
        page.click(".approval-card .ac-allow")
        page.wait_for_selector(".approval-card .ac-err")

        state = page.evaluate(
            """() => {
                const c = document.querySelector('.approval-card');
                const err = c.querySelector('.ac-err');
                return {
                    settled: c.classList.contains('settled'),
                    folded: c.classList.contains('folded'),
                    allowDisabled: c.querySelector('.ac-allow').disabled,
                    denyDisabled: c.querySelector('.ac-deny').disabled,
                    errText: err ? err.textContent : '',
                };
            }"""
        )
        assert not state["settled"], f"403 must not settle card: {state}"
        assert not state["folded"], f"403 must not fold card: {state}"
        assert not state["allowDisabled"], f"allow button should re-enable after 403: {state}"
        assert not state["denyDisabled"], f"deny button should re-enable after 403: {state}"
        assert "403" in state["errText"], f"Expected HTTP 403 in .ac-err: {state}"
        assert "Approvals are given on this machine only." in state["errText"], (
            f"Expected server error message in .ac-err: {state}"
        )

    open_page(
        "chat.html",
        "/",
        run,
        ctx={"body_version": "t", "shell_version": ""},
        api=_api(pending),
        viewport=(1280, 800),
        init_script=INIT,
    )


def test_defcon_403_preserves_confirm_arming_state():
    pending = [
        {
            "approval_id": "ap_dc_403",
            "tier": "defcon",
            "command": "pytest tests/test_example.py",
            "reason": "defcon gate",
            "timeout_minutes": 30,
        }
    ]

    def run(page):
        page.route(
            "**/api/approval/ap_dc_403",
            lambda route: route.fulfill(
                status=403,
                content_type="application/json",
                body=json.dumps({"error": "Approvals are given on this machine only."}),
            ),
        )
        page.wait_for_selector(".approval-card.defcon .dc-confirm")
        page.fill(".approval-card.defcon .dc-confirm", "I UNDERSTAND")
        page.click(".approval-card.defcon .ac-allow")
        page.wait_for_selector(".approval-card.defcon .ac-err")

        state = page.evaluate(
            """() => {
                const c = document.querySelector('.approval-card.defcon');
                return {
                    settled: c.classList.contains('settled'),
                    allowDisabled: c.querySelector('.ac-allow').disabled,
                    denyDisabled: c.querySelector('.ac-deny').disabled,
                    errText: (c.querySelector('.ac-err') || {}).textContent || '',
                };
            }"""
        )
        assert not state["settled"], f"DEFCON 403 must not settle card: {state}"
        assert not state["allowDisabled"], f"DEFCON allow should stay armed while I UNDERSTAND is filled: {state}"
        assert not state["denyDisabled"], f"DEFCON deny should re-enable after 403: {state}"
        assert "403" in state["errText"]

    open_page(
        "chat.html",
        "/",
        run,
        ctx={"body_version": "t", "shell_version": ""},
        api=_api(pending),
        viewport=(1280, 800),
        init_script=INIT,
    )


def test_approval_network_failure_does_not_settle():
    pending = [
        {
            "approval_id": "ap_net_1",
            "tier": "red",
            "command": "echo network-fail",
            "reason": "destructive command",
            "timeout_minutes": 30,
        }
    ]

    def run(page):
        page.route("**/api/approval/ap_net_1", lambda route: route.abort("failed"))
        page.wait_for_selector(".approval-card .ac-allow")
        page.click(".approval-card .ac-allow")
        page.wait_for_selector(".approval-card .ac-err")

        state = page.evaluate(
            """() => {
                const c = document.querySelector('.approval-card');
                return {
                    settled: c.classList.contains('settled'),
                    allowDisabled: c.querySelector('.ac-allow').disabled,
                    denyDisabled: c.querySelector('.ac-deny').disabled,
                    errText: (c.querySelector('.ac-err') || {}).textContent || '',
                };
            }"""
        )
        assert not state["settled"], f"Network error must not settle card: {state}"
        assert not state["allowDisabled"] and not state["denyDisabled"]
        assert state["errText"].strip(), f"Expected non-empty .ac-err on network failure: {state}"

    open_page(
        "chat.html",
        "/",
        run,
        ctx={"body_version": "t", "shell_version": ""},
        api=_api(pending),
        viewport=(1280, 800),
        init_script=INIT,
    )


def test_approval_200_settles_and_folds():
    pending = [
        {
            "approval_id": "ap_ok_1",
            "tier": "red",
            "command": "echo ok",
            "reason": "destructive command",
            "timeout_minutes": 30,
        }
    ]

    def run(page):
        page.route(
            "**/api/approval/ap_ok_1",
            lambda route: route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"ok": True}),
            ),
        )
        page.wait_for_selector(".approval-card .ac-allow")
        page.click(".approval-card .ac-allow")
        page.wait_for_selector(".approval-card.settled.folded")

        state = page.evaluate(
            """() => {
                const c = document.querySelector('.approval-card');
                return {
                    settled: c.classList.contains('settled'),
                    folded: c.classList.contains('folded'),
                    allowed: c.classList.contains('allowed'),
                    verdict: (c.querySelector('.ac-verdict') || {}).textContent || '',
                    allowDisabled: c.querySelector('.ac-allow').disabled,
                };
            }"""
        )
        assert state["settled"] and state["folded"] and state["allowed"], state
        assert "allowed" in state["verdict"].lower(), state
        assert state["allowDisabled"], state

    open_page(
        "chat.html",
        "/",
        run,
        ctx={"body_version": "t", "shell_version": ""},
        api=_api(pending),
        viewport=(1280, 800),
        init_script=INIT,
    )
