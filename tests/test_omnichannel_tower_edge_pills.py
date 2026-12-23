"""Acceptance tests for Tower & Edge synced pills, duplicate-tap $0 guard & unified history."""
from __future__ import annotations

import asyncio
import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import _assets
import jinja2
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness import pill_sync
from harness.channel_owners import Owners
from harness.channels import ChannelHub
from harness.journal import ConversationJournal

CHAT_HTML = ROOT / "tower" / "templates" / "chat.html"
EDGE_TOK = "a" * 64
EDGE_H = {"X-Edge-Token": EDGE_TOK}


@pytest.fixture(autouse=True)
def _clean_pills(monkeypatch):
    from harness import ui_approval
    monkeypatch.setattr(ui_approval, "_closed", {})
    pill_sync.reset()
    yield
    pill_sync.reset()


@pytest.fixture
def bg_loop():
    ev = asyncio.new_event_loop()
    t = threading.Thread(target=ev.run_forever, daemon=True)
    t.start()
    yield ev
    ev.call_soon_threadsafe(ev.stop)
    t.join(timeout=2)


def _parse_sse(resp):
    out = []
    for block in resp.get_data(as_text=True).split("\n\n"):
        if block.startswith("data: "):
            out.append(json.loads(block[6:]))
    return out


def _build_test_tower(tmp_path, bg_loop, reply_text="Ready.\n\n[[options: Merge | Hold]]"):
    from tower.app import create_tower

    mem_dir = tmp_path / "memory"
    jdir = mem_dir / "journal"
    jdir.mkdir(parents=True)
    journal = ConversationJournal(str(jdir))

    calls = []
    mirrors = []
    reply_box = {"text": reply_text}

    async def respond(content, channel_id="default", progress=None, turn_id=None, origin="user"):
        cur_reply = reply_box["text"]
        calls.append({"content": content, "channel_id": channel_id, "turn_id": turn_id})
        journal.append("user", content if isinstance(content, str) else "[media]", channel=channel_id, meta={"turn": turn_id or "t1", "origin": origin})
        journal.append("assistant", cur_reply, channel=channel_id, meta={"turn": turn_id or "t1", "model": "test-model"})
        return cur_reply

    hub = ChannelHub(journal_getter=lambda: journal)

    async def spy_mirror(user_text, r_text, *, origin_surface, pill_group_id=None):
        opts_gid = pill_group_id
        if not opts_gid:
            from harness import pills as _pills
            _, opts = _pills.split(r_text)
            if opts:
                opts_gid = pill_sync.register_group(opts, channel="tower")
        mirrors.append(
            {
                "user_text": user_text,
                "reply_text": r_text,
                "origin_surface": origin_surface,
                "pill_group_id": opts_gid,
            }
        )
        return opts_gid

    hub.mirror_owner_turn = spy_mirror

    agent = SimpleNamespace(
        journal=journal,
        memory=SimpleNamespace(memory_dir=str(mem_dir)),
        channels=hub,
        conversations={},
        last_usage={},
        last_media={},
        provider=SimpleNamespace(name="gemini"),
        model="test-model",
        respond=respond,
        clear_history=MagicMock(),
        live_channels=lambda: set(),
    )
    sched = SimpleNamespace(_loop=bg_loop, hub=hub)
    app = create_tower(agent, scheduler=sched)
    app.edge.saver = lambda tok: None
    app.edge.set_token(EDGE_TOK)
    app._test_reply_box = reply_box
    return app, agent, journal, calls, mirrors


def test_unified_owner_dm_rows_appear_in_tower_and_edge_history(tmp_path, bg_loop, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DATA_ROOT", str(tmp_path))
    app, _agent, journal, _calls, _mirrors = _build_test_tower(tmp_path, bg_loop)

    owners = Owners(tmp_path)
    owners.bind("aedelgard-discord", "42", conv="555111222")
    owners.set_default_place("aedelgard-discord", "555111222")

    journal.append("user", "hello from tower", channel="tower")
    journal.append("assistant", "tower answer", channel="tower")
    journal.append("user", "hello from discord dm", channel="555111222")
    journal.append("assistant", "discord dm answer", channel="555111222")
    journal.append("user", "guild noise", channel="999888777")

    client = app.test_client()
    th = client.get("/api/history?channel=tower").get_json()
    texts = [row["text"] for row in th["history"]]
    assert texts == [
        "hello from tower",
        "tower answer",
        "hello from discord dm",
        "discord dm answer",
    ]
    assert "pills" in th

    eh = client.get("/api/edge/history", headers=EDGE_H).get_json()
    etexts = [row["text"] for row in eh["messages"]]
    assert etexts == [
        "hello from tower",
        "tower answer",
        "hello from discord dm",
        "discord dm answer",
    ]


def test_tower_chat_send_registers_pills_claims_once_and_blocks_duplicate_tap(
    tmp_path, bg_loop, monkeypatch
):
    monkeypatch.setenv("AEDELGARD_DATA_ROOT", str(tmp_path))
    app, _agent, _journal, calls, mirrors = _build_test_tower(tmp_path, bg_loop)
    client = app.test_client()

    # 1. Initial Tower turn produces options -> registers pill_group_id and mirrors turn
    r1 = client.post("/api/chat/send", json={"message": "What next?"})
    assert r1.status_code == 200
    turn_id = r1.get_json()["turn_id"]

    # Wait for background turn completion (generous bound under -n auto gate load)
    deadline = time.time() + 15.0
    while time.time() < deadline and not mirrors:
        time.sleep(0.03)
    assert len(calls) == 1
    assert len(mirrors) == 1
    assert mirrors[0]["origin_surface"] == "tower"
    gid = pill_sync.active_group("tower")["id"]
    assert gid

    # 2. Simulate operator tapping the pill on Discord first:
    claim_dc = pill_sync.claim(gid, choice="Merge", surface="discord")
    assert claim_dc["accepted"] is True

    # 3. Stale duplicate tap on Tower with same pill_group_id returns 200 already_settled ($0.00)
    r_dup = client.post("/api/chat/send", json={"message": "Hold", "pill_group_id": gid})
    assert r_dup.status_code == 200
    dup_body = r_dup.get_json()
    assert dup_body["already_settled"] is True
    assert dup_body["settled"]["choice"] == "Merge"
    assert dup_body["settled"]["surface"] == "discord"
    assert len(calls) == 1  # zero extra agent.respond calls!

    # 4. Freeform message on Tower retires a fresh active group (use an option-less reply
    # so bg_loop finishing _run() cannot race-register a third group before our assertion,
    # and drain the background turn before tmp_path teardown).
    app._test_reply_box["text"] = "Noted."
    gid2 = pill_sync.register_group(["Retry", "Skip"], channel="tower")
    r_free = client.post("/api/chat/send", json={"message": "Typed manually"})
    assert r_free.status_code == 200
    assert pill_sync.active_group("tower") is None
    settled_ids = {s["id"]: s for s in pill_sync.settled_view("tower")}
    assert settled_ids[gid2]["outcome"] == "freeform"
    assert settled_ids[gid2]["surface"] == "tower"

    deadline2 = time.time() + 15.0
    while time.time() < deadline2 and len(mirrors) < 2:
        time.sleep(0.03)
    assert len(mirrors) == 2
    assert pill_sync.active_group("tower") is None


def test_edge_poll_delivers_settled_pills_once_then_returns_to_204_and_guards_stream(
    tmp_path, bg_loop, monkeypatch
):
    monkeypatch.setenv("AEDELGARD_DATA_ROOT", str(tmp_path))
    app, _agent, _journal, calls, mirrors = _build_test_tower(tmp_path, bg_loop)
    client = app.test_client()

    # Empty poll is still 204
    assert client.get("/api/edge/poll", headers=EDGE_H).status_code == 204

    # Register & settle a pill group on Tower
    gid = pill_sync.register_group(["Ship", "Wait"], channel="tower")
    pill_sync.claim(gid, choice="Ship", surface="tower")

    # Next Edge poll delivers pills_settled once
    p1 = client.get("/api/edge/poll", headers=EDGE_H)
    assert p1.status_code == 200
    p1_json = p1.get_json()
    assert any(
        s["id"] == gid and s["choice"] == "Ship" and s["surface"] == "tower"
        for s in p1_json.get("pills_settled", [])
    )

    # Subsequent idle Edge poll returns cleanly to 204 (no 10-minute 200 spam)
    assert client.get("/api/edge/poll", headers=EDGE_H).status_code == 204

    # Duplicate tap on /api/edge/stream with already-settled pill_group_id runs 0 LLM calls
    evs_dup = _parse_sse(
        client.post(
            "/api/edge/stream",
            headers=EDGE_H,
            json={"message": "Wait", "pill_group_id": gid},
        )
    )
    assert evs_dup[-1]["t"] == "done"
    assert evs_dup[-1].get("already_settled") is True
    assert len(calls) == 0

    # Normal Edge stream turn mirrors with origin_surface='edge' and returns pill_group_id
    evs_real = _parse_sse(
        client.post("/api/edge/stream", headers=EDGE_H, json={"message": "Go from Edge"})
    )
    assert evs_real[-1]["t"] == "done"
    assert evs_real[-1].get("pill_group_id")
    assert len(calls) == 1
    assert any(m["origin_surface"] == "edge" for m in mirrors)


def test_browser_tower_pills_retire_when_settled_on_discord_and_send_group_id():
    pw = pytest.importorskip("playwright.sync_api")
    rendered = jinja2.Template(CHAT_HTML.read_text(encoding="utf-8")).render(
        body_version="t", shell_version=""
    )

    state = {
        "history": [
            {
                "id": "m1",
                "ts": "2026-12-22T11:00:00+00:00",
                "role": "assistant",
                "origin": "mind",
                "text": "Ready to merge?\n\n[[options: Approve | Defer]]",
                "display_text": "Ready to merge?\n\n[[options: Approve | Defer]]",
                "display_body": "Ready to merge?\n\n[[options: Approve | Defer]]",
                "pill_group_id": "pg_browser_1",
            }
        ],
        "pills": {
            "active": {"id": "pg_browser_1", "options": ["Approve", "Defer"]},
            "settled": [],
        },
        "sent_bodies": [],
    }

    with pw.sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page()

            def route(r):
                url = r.request.url
                path = url[len("http://body.test"):].split("?", 1)[0] if url.startswith("http://body.test") else ""
                if _assets.serve(r, path):
                    return
                if path in ("/", "/chat"):
                    r.fulfill(status=200, content_type="text/html", body=rendered)
                elif path == "/api/history":
                    r.fulfill(
                        status=200,
                        content_type="application/json",
                        body=json.dumps({"history": state["history"], "pills": state["pills"]}),
                    )
                elif path == "/api/chat/send":
                    payload = json.loads(r.request.post_data or "{}")
                    state["sent_bodies"].append(payload)
                    r.fulfill(
                        status=200,
                        content_type="application/json",
                        body=json.dumps({"already_settled": True, "settled": {"id": "pg_browser_2", "choice": payload.get("message"), "surface": "tower", "outcome": "chosen"}}),
                    )
                elif path == "/api/chat/active":
                    r.fulfill(status=200, content_type="application/json", body='{"alive":false}')
                elif path == "/api/approvals":
                    r.fulfill(
                        status=200,
                        content_type="application/json",
                        body=json.dumps({"pending": [], "closed": [], "pills": state["pills"]}),
                    )
                else:
                    r.fulfill(status=200, content_type="application/json", body="{}")

            page.route("**/*", route)
            page.goto("http://body.test/", wait_until="domcontentloaded")
            page.wait_for_selector("#thread .pills .pill")

            # S006 guard: confirm real /static/aedelgard-chat.css loaded with non-zero cssRules
            rule_count = page.evaluate(
                """() => {
                    let total = 0;
                    for (const s of Array.from(document.styleSheets)) {
                        if ((s.href || '').includes('/static/aedelgard-chat.css')) {
                            total += s.cssRules.length;
                        }
                    }
                    return total;
                }"""
            )
            assert rule_count > 0

            assert page.locator("#thread .pills .pill").all_inner_texts() == ["Approve", "Defer"]

            # Simulate Discord settling pg_browser_1, then trigger history refresh
            state["pills"] = {
                "active": None,
                "settled": [
                    {
                        "id": "pg_browser_1",
                        "outcome": "chosen",
                        "choice": "Approve",
                        "surface": "discord",
                    }
                ],
            }
            page.evaluate(
                """() => {
                    Object.defineProperty(document, 'visibilityState', {value: 'visible', configurable: true});
                    document.dispatchEvent(new Event('visibilitychange'));
                }"""
            )
            page.wait_for_function(
                "() => document.querySelectorAll('#thread .pills button.pill:not([disabled])').length === 0",
                timeout=3000,
            )
            thread_text = page.locator("#thread").inner_text()
            assert "Approve" in thread_text and "discord" in thread_text.lower()

            # Add a second message with active group pg_browser_2 and click it -> sends pill_group_id
            state["history"].append(
                {
                    "id": "m2",
                    "ts": "2026-12-22T11:01:00+00:00",
                    "role": "assistant",
                    "origin": "mind",
                    "text": "Tag release?\n\n[[options: Tag now | Skip]]",
                    "display_text": "Tag release?\n\n[[options: Tag now | Skip]]",
                    "display_body": "Tag release?\n\n[[options: Tag now | Skip]]",
                    "pill_group_id": "pg_browser_2",
                }
            )
            state["pills"] = {
                "active": {"id": "pg_browser_2", "options": ["Tag now", "Skip"]},
                "settled": state["pills"]["settled"],
            }
            page.evaluate(
                """() => {
                    Object.defineProperty(document, 'visibilityState', {value: 'visible', configurable: true});
                    document.dispatchEvent(new Event('visibilitychange'));
                }"""
            )
            page.wait_for_selector("#thread .pills button.pill:not([disabled])", timeout=3000)
            page.locator("#thread .pills button.pill:not([disabled])").first.click()
            page.wait_for_function("() => true")
            time.sleep(0.1)
            assert state["sent_bodies"]
            assert state["sent_bodies"][-1]["message"] == "Tag now"
            assert state["sent_bodies"][-1]["pill_group_id"] == "pg_browser_2"
        finally:
            browser.close()


def test_browser_edge_standalone_pills_retire_on_poll_and_consume_group_id_once():
    pw = pytest.importorskip("playwright.sync_api")
    edge_html = (ROOT / "tower" / "edge_widget" / "index.html").read_text(encoding="utf-8")
    stream_payloads = []
    poll_state = {
        "body": {
            "type": "status",
            "approvals": [],
            "approvals_closed": [],
            "pills_active": {"id": "pg_edge_1", "options": ["Ship", "Wait"]},
            "pills_settled": [],
        }
    }
    hist_state = {
        "messages": [
            {
                "role": "gal",
                "text": "Deploy edge cut?\n\n[[options: Ship | Wait]]",
                "display_text": "Deploy edge cut?\n\n[[options: Ship | Wait]]",
                "time": "12:00",
                "pill_group_id": "pg_edge_1",
            }
        ],
        "pills": {
            "active": {"id": "pg_edge_1", "options": ["Ship", "Wait"]},
            "settled": [],
        },
    }

    with pw.sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            page = browser.new_page()
            page.add_init_script(
                f"window.towerUrl = 'http://edge.test'; window.edgeToken = '{EDGE_TOK}';"
            )

            def route(r):
                url = r.request.url
                path = url[len("http://edge.test"):].split("?", 1)[0] if url.startswith("http://edge.test") else ""
                # Standalone iCUE widget must NOT depend on /static/pill-sync.js
                if path.startswith("/static/"):
                    r.fulfill(status=404, content_type="text/plain", body="not in iCUE bundle")
                elif path == "/widget":
                    r.fulfill(status=200, content_type="text/html", body=edge_html)
                elif path == "/api/edge/history":
                    r.fulfill(status=200, content_type="application/json", body=json.dumps(hist_state))
                elif path == "/api/edge/poll":
                    r.fulfill(status=200, content_type="application/json", body=json.dumps(poll_state["body"]))
                elif path == "/api/edge/status":
                    r.fulfill(status=200, content_type="application/json", body='{"ok":true,"pill_label_max":500}')
                elif path == "/api/edge/stream":
                    body = json.loads(r.request.post_data or "{}")
                    stream_payloads.append(body)
                    if body.get("pill_group_id"):
                        sse = (
                            'data: {"t":"turn","v":1}\n\n'
                            'data: {"t":"done","v":"","display_v":"","already_settled":true,'
                            '"settled":{"id":"' + body["pill_group_id"] + '","outcome":"chosen","choice":"Ship","surface":"discord"}}\n\n'
                        )
                    else:
                        sse = (
                            'data: {"t":"turn","v":2}\n\n'
                            'data: {"t":"done","v":"Manual ok.","display_v":"Manual ok."}\n\n'
                        )
                    r.fulfill(status=200, content_type="text/event-stream", body=sse)
                else:
                    r.fulfill(status=200, content_type="application/json", body="{}")

            page.route("**/*", route)
            page.goto("http://edge.test/widget", wait_until="domcontentloaded")
            page.wait_for_selector("#messages .pills button.pill", timeout=3000)

            assert page.evaluate("() => typeof (window.AePillSync && window.AePillSync.reconcile) === 'function'")

            # 1. Tapping a pill sends pill_group_id, and already_settled retires it with the winner note
            page.locator("#messages .pills button.pill").first.click()
            page.wait_for_function(
                "() => document.querySelectorAll('#messages .pills.pills-retired').length === 1",
                timeout=3000,
            )
            assert stream_payloads[-1]["pill_group_id"] == "pg_edge_1"
            assert "via discord" in page.locator("#messages").inner_text().lower()

            # 2. A subsequent freeform message must NOT reuse the consumed pendingPillGroupId
            page.fill("#msg-input", "Follow-up typed note")
            page.evaluate("() => sendMessage()")
            page.wait_for_function("() => document.querySelectorAll('#messages .msg.gal').length >= 2", timeout=3000)
            assert len(stream_payloads) == 2
            assert "pill_group_id" not in stream_payloads[-1]
        finally:
            browser.close()
