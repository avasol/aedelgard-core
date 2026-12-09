"""THE HELD THOUGHT in the real chat page: Enter mid-turn holds, the harness
tray (not the thread, not a pill) shows the turn's state, and opens the held
prompts only when the body says the turn has ended."""
from __future__ import annotations

import os

from _tower_page import open_page

ES_STUB = """window.__es=[];window.EventSource=class{constructor(u){this.url=u;this.readyState=1;window.__es.push(this);}
  close(){this.readyState=2;}};EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;"""

LONG = ("Also check whether the drone report from the gauntlet run mentions the cache misses, "
        "and if it does, put the numbers next to the ones from last week before you write anything up.\n"
        "Then the docs.")


def _held(n, text, ready):
    return {"sha": f"{n:x}" * 64, "short": (f"{n:x}" * 12)[:12], "text": text, "turn_id": "9f2c41ab77e0",
            "ts": 0, "position": n, "ready": ready, "folded": text != text.split("\n")[0][:140],
            "preview": text.split("\n")[0][:139] + ("…" if len(text) > 140 or "\n" in text else ""),
            "written": "14:03:1%d UTC" % n}


def _flow(shot_dir=None):
    st = {"turn": {"running": True, "turn_id": "9f2c41ab77e0"}, "held": [], "drones_running": 2}

    composed = "[Harness \u00b7 prompt buffer] held ... \u2500\u2500 Current prompt (written after the result) \u2500\u2500\nnow ship it"

    def compose(args, method="POST"):
        st["held"] = st["held"][:1]
        return dict(st, message=composed, sent=["2" * 64])

    def buffer(args, method="GET"):
        if method == "POST":
            n = len(st["held"]) + 1
            st["held"].append(_held(n, "Then tighten the tray copy." if n > 1 else LONG, False))
        return st

    def fn(page):
        page.wait_for_selector("#heldTray[data-turn='running']")
        out = {"running_text": page.inner_text("#heldTray .ht-head"),
               "in_thread": page.evaluate("!!document.getElementById('heldTray').closest('#thread')"),
               "above_composer": page.evaluate(
                   "(document.getElementById('heldTray').compareDocumentPosition(document.querySelector('.chatcol .composer')) & 4) > 0 && "
                   "document.getElementById('heldTray').parentNode === document.querySelector('.chatcol .composer').parentNode")}
        # a turn is running in the page itself
        page.fill("#input", "start the gauntlet write-up")
        page.keyboard.press("Enter")
        page.wait_for_function("document.querySelector('#send').classList.contains('halt')")
        out["placeholder"] = page.get_attribute("#input", "placeholder")
        # mid-turn: Enter holds, twice; nothing goes to /api/chat/send
        for text in ("a later thought", "another"):
            page.fill("#input", text)
            page.keyboard.press("Enter")
        page.wait_for_function("document.querySelectorAll('#heldTray .ht-slip').length === 2")
        out["input_after_hold"] = page.input_value("#input")
        out["sealed"] = page.evaluate("""[...document.querySelectorAll('#heldTray .ht-slip')].map(s => ({
            sealed: s.classList.contains('sealed'),
            insert: s.querySelector('.ht-insert').disabled, carry: s.querySelector('.ht-carry').disabled,
            discard: s.querySelector('.ht-quiet').disabled}))""")
        if shot_dir:
            page.wait_for_timeout(300)
            page.screenshot(path=os.path.join(shot_dir, "held-running.png"))
        # the harness ends the turn
        st["turn"] = {"running": False, "turn_id": None}
        st["drones_running"] = 0
        st["held"] = [dict(h, ready=True) for h in st["held"]]
        page.evaluate("AeHold.sync()")
        page.wait_for_selector("#heldTray[data-turn='ended']")
        out["ended_text"] = page.inner_text("#heldTray .ht-head")
        out["opened"] = page.evaluate("document.getElementById('heldTray').classList.contains('ht-opened')")
        out["open"] = page.evaluate("""[...document.querySelectorAll('#heldTray .ht-slip')].map(s => ({
            insert: s.querySelector('.ht-insert').disabled, carry: s.querySelector('.ht-carry').disabled,
            fold: !!s.querySelector('details.ht-fold'), sha: s.querySelector('.ht-sha').textContent}))""")
        page.click("#heldTray .ht-slip:first-child details.ht-fold summary")
        out["full"] = page.inner_text("#heldTray .ht-slip:first-child .ht-full")
        page.click("#heldTray .ht-slip:nth-child(2) .ht-insert")
        out["riders"] = page.inner_text("#heldTray .ht-riders")
        out["pills_in_thread"] = page.evaluate("document.querySelectorAll('#thread .pills').length")
        if shot_dir:
            page.wait_for_timeout(1200)
            page.screenshot(path=os.path.join(shot_dir, "held-ended.png"))
        # the page's own stream ends too; the next send carries the rider
        sent = []
        page.on("request", lambda r: sent.append(r.post_data) if r.url.endswith("/api/chat/send") else None)
        page.evaluate("""__es[__es.length-1].onmessage({data: JSON.stringify({type: 'done', text: 'Done.',
            display_text: 'Done.', display_body: 'Done.', status: '', status_known: false, actions: []})})""")
        page.wait_for_function("!document.querySelector('#send').classList.contains('halt')")
        page.fill("#input", "now ship it")
        page.keyboard.press("Enter")
        page.wait_for_function("document.querySelector('#thread .ht-badge')")
        out["badge"] = page.inner_text("#thread .ht-badge")
        out["last_user"] = page.evaluate("[...document.querySelectorAll('#thread .msg')].map(m => m.innerText).join('\\n')")
        page.wait_for_timeout(100)
        out["sent"] = sent
        return out

    return open_page(fn, init_script=ES_STUB, viewport=(1280, 900),
                     api={"/api/chat/buffer": buffer, "/api/chat/send": {"turn_id": "t-page"},
                          "/api/chat/buffer/compose": compose,
                          "/api/history": {"history": []}})


def test_mid_turn_prompts_are_held_and_open_only_when_the_harness_ends_the_turn():
    out, errors, calls = _flow(os.environ.get("AE_SHOTS"))
    assert not errors, errors
    assert not out["in_thread"] and out["above_composer"]          # harness furniture, not conversation
    assert "HARNESS" in out["running_text"].upper() and "TURN RUNNING" in out["running_text"].upper()
    assert "Interrupt turn" in out["running_text"] and "2 drones still at work" in out["running_text"]
    assert "holds" in out["placeholder"]
    assert out["input_after_hold"] == ""
    assert [c for c in calls if c == ("POST", "/api/chat/send")] == [("POST", "/api/chat/send")] * 2   # the first prompt, then the rider send; holds never send
    assert [c for c in calls if c == ("POST", "/api/chat/buffer")] == [("POST", "/api/chat/buffer")] * 2
    assert all(s["sealed"] and s["insert"] and s["carry"] and not s["discard"] for s in out["sealed"])
    assert "TURN COMPLETE" in out["ended_text"].upper() and "2 held prompts" in out["ended_text"]
    assert out["opened"]
    assert all(not s["insert"] and not s["carry"] for s in out["open"])
    assert out["open"][0]["fold"] and not out["open"][1]["fold"]
    assert "Then the docs." in out["full"]
    assert "1 held prompt will ride with your next send" in out["riders"]
    assert out["pills_in_thread"] == 0
    # insert alongside: the harness composed the wire text; the bubble shows the operator's words and a harness note
    assert out["sent"] and '"message": "[Harness' in out["sent"][-1].replace('":"', '": "')
    assert "held prompt" in out["badge"] and "222222222222" in out["badge"]
    assert "now ship it" in out["last_user"] and "[Harness" not in out["last_user"]


def test_the_tray_is_its_own_file_and_sets_text_never_markup():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    js = (root / "tower/static/prompt-buffer.js").read_text(encoding="utf-8")
    html = (root / "tower/templates/chat.html").read_text(encoding="utf-8")
    assert "innerHTML" not in js
    assert "/static/prompt-buffer.js" in html and "/static/prompt-buffer.css" in html
