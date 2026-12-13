"""Interrupt turn is never silent: the tray says interrupting, then forcing
once the server's grace has passed, then cancelled when the harness reports
the turn gone, or why it failed."""
from __future__ import annotations

from _tower_page import open_page

ES_STUB = """window.__es=[];window.EventSource=class{constructor(u){this.url=u;this.readyState=1;window.__es.push(this);}
  close(){this.readyState=2;}};EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;"""

CTX = {"body_version": "test", "shell_version": "", "reveal_token": "", "approval_token": ""}


def _run(halt_reply):
    st = {"turn": {"running": True, "turn_id": "abc123"}, "held": [], "drones_running": 0}
    asked = []

    def halt(args, method="POST"):
        asked.append(method)
        return halt_reply

    def fn(page):
        page.wait_for_selector("#heldTray[data-turn='running'] .ht-interrupt")
        page.click(".ht-interrupt")
        seen = {}
        if halt_reply.get("halted"):
            page.wait_for_function("document.querySelector('.ht-interrupt').textContent.includes('Interrupting')")
            seen["interrupting"] = page.inner_text("#heldTray .ht-note")
            seen["disabled"] = page.evaluate("document.querySelector('.ht-interrupt').disabled")
            page.wait_for_function("(document.querySelector('.ht-interrupt')||{}).textContent==='Forcing…'", timeout=8000)
            seen["forcing"] = page.inner_text("#heldTray .ht-note")
            st["turn"] = {"running": False, "turn_id": None}
            page.wait_for_function("document.querySelector('#heldTray .ht-note').textContent==='Turn cancelled.'", timeout=8000)
            seen["cancelled"] = True
        else:
            page.wait_for_function("document.querySelector('#heldTray .ht-note').textContent.startsWith('Could not interrupt')", timeout=8000)
            seen["failed"] = page.inner_text("#heldTray .ht-note")
            seen["button"] = page.inner_text(".ht-interrupt")
        return seen

    out, errors, _ = open_page(fn, ctx=CTX, init_script=ES_STUB, api={
        "/api/chat/buffer": lambda args, method="GET": st,
        "/api/chat/halt": halt,
        "/api/approvals": {"pending": [], "closed": []},
        "/api/chat/active": {"alive": False},
        "/api/history": {"history": []},
    })
    return out, errors, asked


def test_interrupt_shows_interrupting_then_forcing_then_cancelled():
    out, errors, asked = _run({"status": "ok", "halted": True, "grace_s": 0.5})
    assert not errors, errors
    assert asked == ["POST"]
    assert out["disabled"] is True
    assert "Interrupting" in out["interrupting"]
    assert "Forcing" in out["forcing"]
    assert out["cancelled"]


def test_interrupt_failure_is_shown_with_its_reason():
    out, errors, _ = _run({"status": "ok", "halted": False})
    assert not errors, errors
    assert "no longer sees this turn" in out["failed"]
    assert "Try again" in out["button"]
