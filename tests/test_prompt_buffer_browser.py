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
        composes = []
        page.on("request", lambda r: composes.append(r.post_data) if r.url.endswith("/api/chat/buffer/compose") else None)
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
        out["composes"] = composes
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
    # the composer's own screenshots are counted against the cap before the tray lets go
    assert out["composes"] and '"attached":0' in out["composes"][-1].replace(" ", "")
    assert "now ship it" in out["last_user"] and "[Harness" not in out["last_user"]


def test_the_tray_is_its_own_file_and_sets_text_never_markup():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    js = (root / "tower/static/prompt-buffer.js").read_text(encoding="utf-8")
    html = (root / "tower/templates/chat.html").read_text(encoding="utf-8")
    assert "innerHTML" not in js
    assert "/static/prompt-buffer.js" in html and "/static/prompt-buffer.css" in html


def _png():
    import struct
    import zlib

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b""))


def _posts(page, path):
    import json as _json
    got = []
    page.on("request", lambda r: got.append(_json.loads(r.post_data or "{}"))
            if r.method == "POST" and r.url.endswith(path) else None)
    return got


def test_a_screenshot_written_mid_turn_is_held_with_the_thought_and_leaves_the_composer():
    st = {"turn": {"running": True, "turn_id": "9f2c41ab77e0"}, "held": [], "drones_running": 0}

    def buffer(args, method="GET"):
        if method == "POST":
            h = _held(1, "Check this for later.", False)
            h["image_count"] = 1
            st["held"] = [h]
        return st

    def fn(page):
        holds = _posts(page, "/api/chat/buffer")
        page.wait_for_selector("#heldTray[data-turn='running']")
        page.fill("#input", "start")
        page.keyboard.press("Enter")
        page.wait_for_function("document.querySelector('#send').classList.contains('halt')")
        page.set_input_files("#fileInput", files=[{"name": "shot.png", "mimeType": "image/png", "buffer": _png()}])
        page.wait_for_function("document.querySelectorAll('#attachbar .thumb').length === 1")
        page.fill("#input", "Check this for later.")
        page.keyboard.press("Enter")
        page.wait_for_function("document.querySelectorAll('#heldTray .ht-slip').length === 1")
        out = {"thumbs": page.evaluate("document.querySelectorAll('#attachbar .thumb').length"),
               "input": page.input_value("#input"), "holds": holds,
               "meta": page.inner_text("#heldTray .ht-meta")}
        # a screenshot on its own is held too
        page.set_input_files("#fileInput", files=[{"name": "shot.png", "mimeType": "image/png", "buffer": _png()}])
        page.wait_for_function("document.querySelectorAll('#attachbar .thumb').length === 1")
        page.keyboard.press("Enter")
        page.wait_for_function("document.querySelectorAll('#attachbar .thumb').length === 0")
        out["holds_after_image_only"] = len(holds)
        return out

    out, errors, calls = open_page(fn, init_script=ES_STUB, api={
        "/api/chat/buffer": buffer, "/api/chat/send": {"turn_id": "t-page"}, "/api/history": {"history": []}})
    assert not errors, errors
    assert out["thumbs"] == 0 and out["input"] == ""
    assert out["holds"][0]["text"] == "Check this for later."
    assert len(out["holds"][0]["images"]) == 1 and out["holds"][0]["images"][0].startswith("data:image/png")
    assert "1 image" in out["meta"]
    assert out["holds_after_image_only"] == 2 and out["holds"][1]["text"] == "" and len(out["holds"][1]["images"]) == 1
    assert [c for c in calls if c == ("POST", "/api/chat/send")] == [("POST", "/api/chat/send")]   # holds never send


def test_carry_on_takes_the_riding_prompts_with_it_and_leaves_the_draft_alone():
    held = [_held(1, "Check this for later.", True), _held(2, "After sending the first screenshot...", True),
            _held(3, "Third issue: the pills.", True)]
    held[0]["image_count"] = 1
    st = {"turn": {"running": False, "turn_id": None}, "held": held, "drones_running": 0}

    def compose(args, method="POST"):
        st["held"] = []
        return dict(st, message="[Harness · prompt buffer] three", images=["data:image/png;base64,QUJD"],
                    sent=[h["sha"] for h in held])

    def fn(page):
        composes, sends = _posts(page, "/api/chat/buffer/compose"), _posts(page, "/api/chat/send")
        page.wait_for_selector("#heldTray[data-turn='ended'] .ht-slip")
        meta = page.inner_text("#heldTray .ht-slip:first-child .ht-meta")
        # the operator's own draft and screenshot sit in the composer
        page.set_input_files("#fileInput", files=[{"name": "mine.png", "mimeType": "image/png", "buffer": _png()}])
        page.wait_for_function("document.querySelectorAll('#attachbar .thumb').length === 1")
        page.fill("#input", "my draft")
        page.click("#heldTray .ht-slip:nth-child(1) .ht-insert")
        page.click("#heldTray .ht-slip:nth-child(2) .ht-insert")
        page.click("#heldTray .ht-slip:nth-child(3) .ht-carry")
        page.wait_for_function("document.querySelector('#thread .ht-badge')")
        page.wait_for_timeout(100)
        return {"meta": meta, "composes": composes, "sends": sends,
                "badge": page.inner_text("#thread .ht-badge"),
                "riders": page.evaluate("!!document.querySelector('#heldTray .ht-riders') && !document.getElementById('heldTray').hidden"),
                "draft": page.input_value("#input"),
                "thumbs": page.evaluate("document.querySelectorAll('#attachbar .thumb').length"),
                "user": page.inner_text("#thread .msg.user")}

    out, errors, _ = open_page(fn, init_script=ES_STUB, api={
        "/api/chat/buffer": lambda a, m="GET": st, "/api/chat/buffer/compose": compose,
        "/api/chat/send": {"turn_id": "t-page"}, "/api/history": {"history": []}})
    assert not errors, errors
    assert "(ended)" in out["meta"] and "1 image" in out["meta"]
    assert out["composes"] == [{"shas": [h["sha"] for h in held], "message": ""}]   # all three, in written order
    assert out["sends"][0]["message"].startswith("[Harness") and out["sends"][0]["images"] == [{"data": "data:image/png;base64,QUJD"}]
    assert "3 held prompts sent" in out["badge"] and not out["riders"]
    assert out["draft"] == "my draft" and out["thumbs"] == 1               # a carry never takes the draft
    assert "Check this for later." in out["user"] and "Third issue" in out["user"]


def test_a_screenshot_added_after_the_thought_can_be_attached_to_it():
    """The composer's screenshot, added after a thought was held, moves onto
    that held prompt from its slip, even while the turn still runs."""
    h = _held(1, "I forgot to add the screenshot.", False)
    st = {"turn": {"running": True, "turn_id": "9f2c41ab77e0"}, "held": [h], "drones_running": 0}

    def attach(args, method="POST"):
        st["held"] = [dict(h, image_count=1, late_images=1)]
        return st

    def fn(page):
        posts = _posts(page, "/api/chat/buffer/attach")
        page.wait_for_selector("#heldTray .ht-slip")
        out = {"before": page.evaluate("!!document.querySelector('#heldTray .ht-attach')")}
        page.set_input_files("#fileInput", files=[{"name": "shot.png", "mimeType": "image/png", "buffer": _png()}])
        page.wait_for_selector("#heldTray .ht-attach")
        out["label"] = page.inner_text("#heldTray .ht-attach")
        out["enabled"] = page.evaluate("!document.querySelector('#heldTray .ht-attach').disabled")
        page.click("#heldTray .ht-attach")
        page.wait_for_function("document.querySelectorAll('#attachbar .thumb').length === 0")
        page.wait_for_function("/1 image/.test(document.querySelector('#heldTray .ht-meta').innerText)")
        out["after"] = page.evaluate("!!document.querySelector('#heldTray .ht-attach')")
        out["posts"] = posts
        return out

    out, errors, calls = open_page(fn, init_script=ES_STUB, api={
        "/api/chat/buffer": st, "/api/chat/buffer/attach": attach, "/api/history": {"history": []}})
    assert not errors, errors
    assert out["before"] is False and out["after"] is False
    assert out["label"] == "Attach 1 image" and out["enabled"]
    assert out["posts"][0]["sha"] == h["sha"] and out["posts"][0]["images"][0].startswith("data:image/png")


def _plus_flow(draft):
    held = [_held(1, "Your next up!", True), _held(2, "PR39 is the next objective!", True)]
    held[0]["image_count"] = 1
    st = {"turn": {"running": False, "turn_id": None}, "held": held, "drones_running": 0}

    def compose(args, method="POST"):
        st["held"] = []
        return dict(st, message="[Harness · prompt buffer] two", images=["data:image/png;base64,QUJD"],
                    sent=[h["sha"] for h in held])

    def fn(page):
        composes, sends = _posts(page, "/api/chat/buffer/compose"), _posts(page, "/api/chat/send")
        page.wait_for_selector("#heldTray[data-turn='ended'] .ht-plus")
        label = page.inner_text("#heldTray .ht-plus")
        if draft:
            page.fill("#input", draft)
        page.click("#heldTray .ht-plus")
        page.wait_for_function("document.querySelector('#thread .ht-badge')")
        page.wait_for_timeout(100)
        return {"label": label, "composes": composes, "sends": sends, "draft": page.input_value("#input"),
                "badge": page.inner_text("#thread .ht-badge")}

    out, errors, _ = open_page(fn, init_script=ES_STUB, api={
        "/api/chat/buffer": lambda a, m="GET": st, "/api/chat/buffer/compose": compose,
        "/api/chat/send": {"turn_id": "t-page"}, "/api/history": {"history": []}})
    assert not errors, errors
    return out, held


def test_send_all_as_one_plusses_every_held_prompt_into_one_turn():
    out, held = _plus_flow("")
    assert "Send all 2 as one" in out["label"]
    assert out["composes"] == [{"shas": [h["sha"] for h in held], "message": ""}]   # both, in written order
    assert len(out["sends"]) == 1 and out["sends"][0]["message"].startswith("[Harness")
    assert out["sends"][0]["images"] == [{"data": "data:image/png;base64,QUJD"}]    # their images go with them
    assert "2 held prompts sent" in out["badge"]


def test_send_all_as_one_takes_the_composer_draft_along():
    out, held = _plus_flow("and then ship it")
    c = out["composes"][0]
    assert c["shas"] == [h["sha"] for h in held] and c["message"] == "and then ship it"
    assert len(out["sends"]) == 1 and out["draft"] == ""


def test_send_all_waits_while_any_held_prompt_is_sealed():
    st = {"turn": {"running": False, "turn_id": None},
          "held": [_held(1, "a", True), _held(2, "b", False)], "drones_running": 0}

    def fn(page):
        page.wait_for_selector("#heldTray .ht-plus")
        return page.evaluate("document.querySelector('#heldTray .ht-plus').disabled")

    out, errors, _ = open_page(fn, init_script=ES_STUB, api={"/api/chat/buffer": st, "/api/history": {"history": []}})
    assert not errors, errors
    assert out is True


def test_tray_stays_still_while_her_heartbeat_turn_runs():
    """A held prompt from an ended Tower turn, then her heartbeat turn starts.

    The tray must not rebuild on every poll (that blinked: each rebuild replayed
    the open animation), must not pulse, and must not call the prompt's turn
    "(ended)" while her turn holds it."""
    held = _held(1, "my ultrawide screen still has black space", True)
    st = {"turn": {"running": False, "turn_id": None}, "held": [held], "drones_running": 0,
          "wake": {"hold": True, "phase": "turn", "kind": "Heartbeat", "seconds": None,
                   "drones": 0, "next_s": None, "window_s": 90}}

    def fn(page):
        page.wait_for_selector("#heldTray[data-turn='held'] .ht-slip")
        page.evaluate("""window.__rebuilds = 0;
            new MutationObserver(m => { window.__rebuilds += m.filter(r => r.removedNodes.length).length; })
              .observe(document.getElementById('heldTray'), {childList: true});""")
        page.wait_for_timeout(4200)   # two to three polls of the buffer
        return {"rebuilds": page.evaluate("window.__rebuilds"),
                "meta": page.inner_text("#heldTray .ht-meta"),
                "lamp": page.evaluate("getComputedStyle(document.querySelector('#heldTray .ht-lamp')).animationName"),
                "opened": page.evaluate("document.getElementById('heldTray').classList.contains('ht-opened')")}

    out, errors, _ = open_page(fn, init_script=ES_STUB,
                               api={"/api/chat/buffer": st, "/api/history": {"history": []}})
    assert not errors, errors
    assert out["rebuilds"] == 0, out
    assert "(ended)" not in out["meta"] and "waits for her heartbeat turn" in out["meta"], out
    assert out["lamp"] == "none" and out["opened"] is False, out
