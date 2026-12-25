"""Three-Screen Omnichannel Sync & Markdown Parity (Tower Chat, Edge Widget, Discord).

Guards the field findings from comparing Tower Chat, the Edge Desk Widget, and
Discord side-by-side during an active owner turn:

1. Live turn-start & turn-end 3-surface sync:
   - Starting an owner turn on Tower (/api/chat/send or /api/chat) or Edge
     (/api/edge/stream) immediately mirrors `💬 **You ({Surface}):** <text>`
     to Discord BEFORE `agent.respond()` finishes, holds an active typing/activity
     lease on Discord while the turn runs, and at turn end delivers ONLY the
     assistant reply (never duplicating the user header).
   - Starting an owner turn on Tower or Discord immediately marks an active
     `owner_turn` (`{"running": True, "surface": ..., "turn_id": ...}`), bumps
     Edge pending turns at turn start (so both 1.4.13 and 1.4.14 reload history
     immediately while the turn runs), exposes the in-flight user message in
     `/api/edge/history`, and emits `owner_turn` transitions on `/api/edge/poll`
     once per state change (returning cleanly to HTTP 204 on steady polls).
   - Standalone `ChannelHub.mirror_owner_turn(...)` calls without a prior
     `start_owner_turn(turn_id)` keep the combined `💬 **You ({Surface}):**`
     single-delivery contract.

2. Edge history dedup, answer-grid flattening, and widget version 1.4.14:
   - Same-timestamp journal entries across non-owner channels (`github` +
     `tower`) or rapid `user` + `assistant` writes never drop a `tower` row in
     `edge_history_messages`.
   - `[[ask: Title]] ... [[/ask]]` grids flatten via `ask_grid.as_plain` in
     Edge history, `/api/edge/stream` `done`, and `EdgeChannel.deliver`.
   - `tower/edge_widget/manifest.json` and `tower/edge_widget/index.html` bump
     to `1.4.14`, and `/api/edge/hello` + `/api/edge/status` report
     `widget_version: "1.4.14"`.

3. Discord multi-backtick inline code & retired-pill Markdown escaping:
   - `ProcessChannel._send` for `aedelgard-discord` normalizes CommonMark
     multi-backtick inline spans (` ```` ```text … ``` ```` `, `` `` `x` `` ``)
     outside fenced code blocks so zero ` ``` ` runs remain in prose, while
     leaving real fenced code blocks byte-for-byte untouched.
   - `DiscordWorker._pill_closed` escapes Markdown characters (`_`, `*`, `~`,
     `` ` ``, `\\`, `|`) inside `choice` and `surface` so `chunk_text` never
     loses its underscore inside `_✓ … · via tower_`.

4. Real Chromium browser parity (S006 — real chat.html & real edge_widget/index.html):
   - Both renderers parse CommonMark N-backtick inline code spans and
     length-matched fenced blocks (`4+` backticks / `~~~`), keeping `*N*`
     outside code as `<em>N</em>` and snake_case prose underscores intact.
   - Untagged `.pills` boxes retire cleanly when `active` is `null` and a
     settled record arrives, and Edge `1.4.14` reacts immediately (`0ms` grace)
     to remote `owner_turn` transitions with `WORKING · VIA TOWER` status.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import _assets
import jinja2
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness import channel_migration as cm
from harness import pill_sync
from harness.channel_host import ProcessChannel
from harness.channel_owners import InboundRouter, Owners
from harness.channels import ChannelHub
from harness.journal import ConversationJournal

CHAT_HTML = ROOT / "tower" / "templates" / "chat.html"
EDGE_HTML = ROOT / "tower" / "edge_widget" / "index.html"
EDGE_MANIFEST = ROOT / "tower" / "edge_widget" / "manifest.json"
DISCORD_SERVER = ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py"

EDGE_TOK = "e" * 64
EDGE_H = {"X-Edge-Token": EDGE_TOK}

FIELD_MARKDOWN_SAMPLE = (
    "Two things collided in that screenshot:\n\n"
    "1. **Why the Markdown turned inside out (`server/main.py:85`, `chunk_text`):**\n"
    "- Cutting inside ```` ```text … ``` ```` leaves chunk *N* unclosed "
    "(`scar.jsonl` and `compass.jsonl` spill out as raw prose), while chunk *N+1* "
    "hits the orphaned closing ```` ``` ```` first and treats it as an **opening** fence.\n"
    "- Inline double backticks `` `nested` `` and snake_case words like foo_bar and baz_qux "
    "stay intact.\n\n"
    "````markdown\n"
    "```python\n"
    "x = 1\n"
    "```\n"
    "````"
)


def _load_discord():
    spec = importlib.util.spec_from_file_location("aedelgard_discord_sync_test", DISCORD_SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def _clean_state(monkeypatch):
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


# ── 1. Live Turn-Start & Turn-End 3-Surface Sync ──────────────────────────


def test_tower_turn_mirrors_user_prompt_at_start_and_reply_only_at_end(
    tmp_path, bg_loop, monkeypatch
):
    from tower.app import create_tower

    monkeypatch.setenv("AEDELGARD_DATA_ROOT", str(tmp_path))
    mem_dir = tmp_path / "memory"
    jdir = mem_dir / "journal"
    jdir.mkdir(parents=True)
    journal = ConversationJournal(str(jdir))

    turn_entered = threading.Event()
    release_turn = threading.Event()

    class _FakeDiscord:
        name = "aedelgard-discord"
        reads_pending = False

        def __init__(self):
            self.deliveries: list[tuple[str, str | None]] = []
            self.activity_active = 0
            self.activity_enters = 0
            self.activity_exits = 0

        def connected(self):
            return True

        async def deliver(self, text, pill_group_id=None):
            self.deliveries.append((text, pill_group_id))
            return True

        @asynccontextmanager
        async def activity(self, conv=None):
            self.activity_active += 1
            self.activity_enters += 1
            try:
                yield
            finally:
                self.activity_active -= 1
                self.activity_exits += 1

    hub = ChannelHub(journal_getter=lambda: journal)
    dc = _FakeDiscord()
    hub.register(dc)
    hub.set_default("aedelgard-discord")

    async def slow_respond(content, channel_id="default", progress=None, turn_id=None, origin="user"):
        journal.append("user", str(content), channel=channel_id, meta={"turn": turn_id or "t1"})
        turn_entered.set()
        while not release_turn.is_set():
            await asyncio.sleep(0.02)
        reply = "Patch built.\n\n[[options: Merge PR | Hold]]"
        journal.append("assistant", reply, channel=channel_id, meta={"turn": turn_id or "t1"})
        return reply

    agent = SimpleNamespace(
        journal=journal,
        memory=SimpleNamespace(memory_dir=str(mem_dir)),
        channels=hub,
        conversations={},
        last_usage={},
        last_media={},
        provider=SimpleNamespace(name="gemini"),
        model="test-model",
        respond=slow_respond,
        clear_history=MagicMock(),
        live_channels=lambda: {"tower"} if turn_entered.is_set() and not release_turn.is_set() else set(),
    )
    sched = SimpleNamespace(_loop=bg_loop, hub=hub)
    app = create_tower(agent, scheduler=sched)
    app.edge.saver = lambda tok: None
    app.edge.set_token(EDGE_TOK)
    client = app.test_client()

    try:
        # Kick off a Tower turn — do NOT release `slow_respond` yet!
        r_send = client.post("/api/chat/send", json={"message": "Fix fence-aware chunk_text"})
        assert r_send.status_code == 200
        assert turn_entered.wait(timeout=3.0), "turn did not enter respond()"

        # While the turn is STILL RUNNING:
        # (a) Discord must ALREADY have received `💬 **You (Tower):** Fix fence-aware chunk_text`
        deadline = time.time() + 0.5
        while time.time() < deadline and not dc.deliveries:
            time.sleep(0.02)
        assert len(dc.deliveries) == 1, f"expected immediate pre-turn Discord mirror, got {dc.deliveries}"
        assert "You (Tower):" in dc.deliveries[0][0]
        assert "Fix fence-aware chunk_text" in dc.deliveries[0][0]
        assert dc.deliveries[0][1] is None
        assert dc.activity_enters >= 1 and dc.activity_active == 1

        # (b) Edge `/api/edge/poll` reports `owner_turn.running == True` & bumped `edge_turns` once,
        #     and `/api/edge/history` already shows the in-flight user message!
        p_mid = client.get("/api/edge/poll", headers=EDGE_H)
        assert p_mid.status_code == 200
        mid_json = p_mid.get_json()
        assert mid_json.get("owner_turn", {}).get("running") is True
        assert mid_json["owner_turn"].get("surface") == "tower"
        unacked_mid = (mid_json.get("edge_turns") or {}).get("unacked") or []
        assert len(unacked_mid) >= 1
        for tid in unacked_mid:
            client.post(f"/api/edge/turn/{tid}/ack", headers=EDGE_H)

        # Steady poll while the same turn keeps running returns 204 (no poll spam!)
        assert client.get("/api/edge/poll", headers=EDGE_H).status_code == 204

        eh_mid = client.get("/api/edge/history", headers=EDGE_H).get_json()
        assert eh_mid["messages"][-1]["role"] == "usr"
        assert eh_mid["messages"][-1]["text"] == "Fix fence-aware chunk_text"

        # Now let the turn finish:
        release_turn.set()
        deadline = time.time() + 3.0
        while time.time() < deadline and len(dc.deliveries) < 2:
            time.sleep(0.02)

        assert len(dc.deliveries) == 2
        reply_msg, reply_gid = dc.deliveries[1]
        assert "Patch built." in reply_msg
        assert "You (Tower):" not in reply_msg, f"user prompt duplicated at turn end:\n{reply_msg}"
        assert reply_gid and reply_gid == pill_sync.active_group("tower")["id"]
        assert dc.activity_active == 0 and dc.activity_exits >= 1

        # Edge poll sees the turn completion transition (`running: False`) and bumped turn counter
        p_end = client.get("/api/edge/poll", headers=EDGE_H)
        assert p_end.status_code == 200
        end_json = p_end.get_json()
        assert end_json.get("owner_turn", {}).get("running") is False
        for tid in (end_json.get("edge_turns") or {}).get("unacked") or []:
            client.post(f"/api/edge/turn/{tid}/ack", headers=EDGE_H)
        assert client.get("/api/edge/poll", headers=EDGE_H).status_code == 204
    finally:
        release_turn.set()


def test_discord_inbound_owner_turn_notifies_edge_at_start_and_end(tmp_path):
    owners = Owners(tmp_path)
    owners.bind(cm.DISCORD_EXT, "42", conv="555111222")
    owners.set_default_place(cm.DISCORD_EXT, "555111222")

    journal = ConversationJournal(str(tmp_path / "journal"))
    hub = ChannelHub(journal_getter=lambda: journal)

    class _FakeTurns:
        def __init__(self):
            self.n = 0
            self.unacked = []

        def begin(self):
            self.n += 1
            return self.n

        def end(self, tid):
            self.unacked.append(tid)

    edge_ch = SimpleNamespace(
        name="edge",
        reads_pending=True,
        connected=lambda: True,
        state=SimpleNamespace(turns=_FakeTurns()),
        deliver=lambda text: asyncio.sleep(0),
    )
    hub.register(edge_ch)

    mid_snapshots = []

    async def fake_respond(content, channel_id):
        mid_snapshots.append(
            (dict(hub.active_owner_turn() or {}), list(edge_ch.state.turns.unacked))
        )
        return "Done from Discord."

    async def fake_send(conv, text, *a, **kw):
        pass

    router = InboundRouter(
        cm.DISCORD_EXT,
        owners,
        respond=fake_respond,
        send=fake_send,
        on_owner_turn=hub.on_external_owner_turn,
        on_owner_turn_start=getattr(hub, "on_external_owner_turn_start", None),
    )
    asyncio.run(
        router.on_message({"conv": "555111222", "sender": "42", "text": "check status"})
    )

    assert len(mid_snapshots) == 1
    active_mid, unacked_mid = mid_snapshots[0]
    assert active_mid.get("running") is True
    assert active_mid.get("surface") == "discord"
    assert active_mid.get("user_text") == "check status"
    assert len(unacked_mid) == 1, "Edge turns must bump at Discord turn start"
    assert (hub.active_owner_turn() or {}).get("running") is not True
    assert len(edge_ch.state.turns.unacked) == 2, "Edge turns must bump again at Discord turn end"


# ── 2. Edge History Dedup, Ask-Grid Flattening & Widget Version 1.4.14 ────


def test_edge_history_preserves_same_timestamp_rows_and_flattens_ask_grid(
    tmp_path, bg_loop, monkeypatch
):
    from tower.app import create_tower

    monkeypatch.setenv("AEDELGARD_DATA_ROOT", str(tmp_path))
    mem_dir = tmp_path / "memory"
    jdir = mem_dir / "journal"
    jdir.mkdir(parents=True)
    journal = ConversationJournal(str(jdir))

    # Simulate a `github` row and a `tower` row sharing the exact same ISO timestamp,
    # plus a `user` and `assistant` row sharing the same timestamp (containing an ask grid).
    fixed_day = time.strftime("%Y-%m-%d", time.gmtime())
    jfile = jdir / f"{fixed_day}.jsonl"
    rows = [
        {"id": "1", "ts": f"{fixed_day}T20:52:55+00:00", "channel": "github", "role": "assistant", "content": "internal github ch"},
        {"id": "2", "ts": f"{fixed_day}T20:52:55+00:00", "channel": "tower", "role": "assistant", "content": "🔔 **GitHub** · PR #129 opened"},
        {"id": "3", "ts": f"{fixed_day}T20:53:00+00:00", "channel": "tower", "role": "user", "content": "Ask me two things"},
        {"id": "4", "ts": f"{fixed_day}T20:53:00+00:00", "channel": "tower", "role": "assistant", "content": "Please confirm:\n\n[[ask: Ship checks]]\nMerge PR #128\nCut 1.30.13-mind\n[[/ask]]"},
    ]
    jfile.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    hub = ChannelHub(journal_getter=lambda: journal)
    agent = SimpleNamespace(
        journal=journal,
        memory=SimpleNamespace(memory_dir=str(mem_dir)),
        channels=hub,
        conversations={},
        last_usage={},
        last_media={},
        provider=SimpleNamespace(name="gemini"),
        model="test-model",
        respond=MagicMock(),
        clear_history=MagicMock(),
        live_channels=lambda: set(),
    )
    app = create_tower(agent, scheduler=SimpleNamespace(_loop=bg_loop, hub=hub))
    app.edge.saver = lambda tok: None
    app.edge.set_token(EDGE_TOK)
    client = app.test_client()

    eh = client.get("/api/edge/history", headers=EDGE_H).get_json()
    msgs = eh["messages"]
    assert len(msgs) == 3, f"same-timestamp tower rows must not be dropped: {msgs}"
    assert "PR #129 opened" in msgs[0]["display_text"]
    assert msgs[1]["role"] == "usr" and msgs[1]["text"] == "Ask me two things"
    assert "[[ask:" not in msgs[2]["display_text"], f"raw [[ask:]] leaked to Edge: {msgs[2]['display_text']}"
    assert "Ship checks" in msgs[2]["display_text"]
    assert "Merge PR #128" in msgs[2]["display_text"]

    # /api/edge/hello and /api/edge/status expose widget_version from manifest.json
    expected_ver = json.loads(EDGE_MANIFEST.read_text(encoding="utf-8"))["version"]
    hello = client.get("/api/edge/hello", headers=EDGE_H).get_json()
    status = client.get("/api/edge/status", headers=EDGE_H).get_json()
    assert hello.get("widget_version") == expected_ver
    assert status.get("widget_version") == expected_ver


def test_edge_widget_version_1_4_14_bumped_in_manifest_and_html():
    man = json.loads(EDGE_MANIFEST.read_text(encoding="utf-8"))
    assert tuple(map(int, man["version"].split("."))) >= (1, 4, 14)
    assert f"const WIDGET_VERSION = '{man['version']}';" in EDGE_HTML.read_text(encoding="utf-8")


# ── 3. Discord Multi-Backtick Inline Code & Retired-Pill Escape ───────────


def test_discord_outbound_normalizes_multi_backtick_inline_spans_not_fenced_blocks():
    ch = object.__new__(ProcessChannel)
    ch.name = "aedelgard-discord"
    sent = []

    async def fake_req(method, params, timeout=None):
        sent.append((method, dict(params)))
        return {"ok": True}

    ch.request = fake_req
    asyncio.run(ch._send("555", FIELD_MARKDOWN_SAMPLE))
    assert len(sent) == 1
    out = sent[0][1]["text"]

    # Split off the real 4-backtick fenced block at the bottom:
    prose_part, fenced_part = out.split("````markdown\n", 1)
    # In prose, NO triple-backtick sequence ` ``` ` may remain (or Discord turns
    # inline spans into multi-line code blocks!):
    assert "```" not in prose_part, f"raw triple backticks leaked into Discord prose:\n{prose_part}"
    # Yet the visible text (stripping zero-width \u200b) still shows ```text … ``` and *N*:
    visible_prose = prose_part.replace("\u200b", "")
    assert "```text … ```" in visible_prose
    assert "leaves chunk *N* unclosed" in visible_prose
    assert "`scar.jsonl`" in prose_part
    # And the real fenced code block at the bottom is 100% untouched (no \u200b injected!):
    assert "\u200b" not in fenced_part
    assert "```python\nx = 1\n```\n````" in fenced_part


def test_discord_pill_closed_escapes_underscores_and_markdown_in_choice():
    mod = _load_discord()
    w = object.__new__(mod.DiscordWorker)
    edits = []

    class _FakeMsg:
        id = 777
        content = "Would you like me to dispatch the fix?"

        async def edit(self, **kw):
            edits.append(kw)

    msg = _FakeMsg()
    w._pill_groups = {"grp_1": msg}
    w._live_pill_ids = {777}
    w._pill_msgs = {"555": msg}

    asyncio.run(
        w._pill_closed(
            {
                "id": "grp_1",
                "outcome": "chosen",
                "choice": "Fix fence-aware chunk_text + attach *all* replies > 4000",
                "surface": "tower",
            }
        )
    )
    assert len(edits) == 1
    edited = edits[0]["content"]
    assert edits[0]["view"] is None
    # `chunk_text` underscore and `*all*` asterisks must be escaped inside `_..._`
    # so Discord never strips the underscore into `chunktext`:
    assert r"chunk\_text" in edited, f"underscore was not escaped in Discord edit:\n{edited}"
    assert r"\*all\*" in edited, f"asterisks were not escaped in Discord edit:\n{edited}"


# ── 4. Real Headless Chromium Parity: Tower Chat & Edge Widget (S006) ─────


def test_browser_tower_and_edge_render_multi_backtick_markdown_and_sync_live():
    pw = pytest.importorskip("playwright.sync_api")
    rendered_tower = jinja2.Template(CHAT_HTML.read_text(encoding="utf-8")).render(
        body_version="t", shell_version=""
    )
    edge_src = EDGE_HTML.read_text(encoding="utf-8")

    with pw.sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
        try:
            # --- A. TOWER CHAT (real chat.html + real /static/* assets) ---
            t_page = browser.new_page()
            t_state = {
                "history": [
                    {
                        "id": "m1",
                        "ts": "2026-12-22T20:26:50+00:00",
                        "role": "assistant",
                        "origin": "mind",
                        "text": FIELD_MARKDOWN_SAMPLE + "\n\n[[options: Fix chunk_text | Hold]]",
                        "display_text": FIELD_MARKDOWN_SAMPLE + "\n\n[[options: Fix chunk_text | Hold]]",
                        "display_body": FIELD_MARKDOWN_SAMPLE + "\n\n[[options: Fix chunk_text | Hold]]",
                    }
                ],
                "pills": {"active": None, "settled": []},
            }

            def t_route(r):
                url = r.request.url
                path = url[len("http://body.test"):].split("?", 1)[0] if url.startswith("http://body.test") else ""
                if _assets.serve(r, path):
                    return
                if path in ("/", "/chat"):
                    r.fulfill(status=200, content_type="text/html", body=rendered_tower)
                elif path == "/api/history":
                    r.fulfill(status=200, content_type="application/json", body=json.dumps(t_state))
                elif path == "/api/approvals":
                    r.fulfill(status=200, content_type="application/json", body=json.dumps({"pending": [], "closed": [], "pills": t_state["pills"]}))
                elif path == "/api/chat/active":
                    r.fulfill(status=200, content_type="application/json", body='{"alive":false}')
                else:
                    r.fulfill(status=200, content_type="application/json", body="{}")

            t_page.route("**/*", t_route)
            t_page.goto("http://body.test/", wait_until="domcontentloaded")
            t_page.wait_for_selector("#thread .msg.assistant", timeout=4000)

            t_check = t_page.evaluate(
                """() => {
                    const msg = document.querySelector('#thread .msg.assistant .body');
                    const codes = Array.from(msg.querySelectorAll(':scope p code, :scope li code')).map(c => c.textContent);
                    const ems = Array.from(msg.querySelectorAll('em')).map(e => e.textContent);
                    const pres = Array.from(msg.querySelectorAll('pre code')).map(p => p.textContent);
                    return {codes, ems, pres, text: msg.innerText};
                }"""
            )
            assert "```text … ```" in t_check["codes"], f"Tower failed 4-backtick inline span: {t_check}"
            assert "```" in t_check["codes"], f"Tower failed ``` inline span: {t_check}"
            assert "`nested`" in t_check["codes"], f"Tower failed 2-backtick inline span: {t_check}"
            assert "scar.jsonl" in t_check["codes"], f"Tower inverted code/prose parity: {t_check}"
            assert "N" in t_check["ems"] and "N+1" in t_check["ems"], f"Tower trapped *N* inside code: {t_check}"
            assert any("```python\nx = 1\n```" in b for b in t_check["pres"]), f"Tower closed 4-backtick fence early: {t_check['pres']}"

            # Untagged `.pills` box on Tower retires when settled arrives even if active is null:
            assert t_page.locator("#thread .pills button.pill:not([disabled])").count() == 2
            t_state["pills"] = {
                "active": None,
                "settled": [{"id": "pg_untagged_1", "outcome": "chosen", "choice": "Fix chunk_text", "surface": "discord"}],
            }
            t_page.evaluate("() => window.AePillSync.reconcile(" + json.dumps(t_state["pills"]) + ")")
            assert t_page.locator("#thread .pills button.pill:not([disabled])").count() == 0
            assert "Fix chunk_text" in t_page.locator("#thread .pills.pills-retired").inner_text()

            # --- B. EDGE WIDGET (real tower/edge_widget/index.html standalone) ---
            e_page = browser.new_page()
            e_page.add_init_script(
                f"window.towerUrl = 'http://edge.test'; window.edgeToken = '{EDGE_TOK}'; window.pollSecs = 2;"
            )
            e_state = {
                "history_calls": 0,
                "messages": [
                    {
                        "role": "gal",
                        "text": FIELD_MARKDOWN_SAMPLE + "\n\n[[options: Fix chunk_text | Hold]]",
                        "display_text": FIELD_MARKDOWN_SAMPLE + "\n\n[[options: Fix chunk_text | Hold]]",
                        "time": "21:27",
                        # Deliberately omit pill_group_id to test untagged pill retirement!
                    }
                ],
                "pills": {"active": None, "settled": []},
                "poll": None,  # 204 until set
            }

            def e_route(r):
                url = r.request.url
                path = url[len("http://edge.test"):].split("?", 1)[0] if url.startswith("http://edge.test") else ""
                if path.startswith("/static/"):
                    r.fulfill(status=404, content_type="text/plain", body="standalone")
                elif path == "/widget":
                    r.fulfill(status=200, content_type="text/html", body=edge_src)
                elif path == "/api/edge/history":
                    e_state["history_calls"] += 1
                    r.fulfill(
                        status=200,
                        content_type="application/json",
                        body=json.dumps({"messages": e_state["messages"], "pills": e_state["pills"]}),
                    )
                elif path == "/api/edge/poll":
                    if e_state["poll"] is None:
                        r.fulfill(status=204, body="")
                    else:
                        r.fulfill(status=200, content_type="application/json", body=json.dumps(e_state["poll"]))
                elif path == "/api/edge/status":
                    r.fulfill(status=200, content_type="application/json", body='{"ok":true,"pill_label_max":500,"widget_version":"1.4.14"}')
                else:
                    r.fulfill(status=200, content_type="application/json", body="{}")

            e_page.route("**/*", e_route)
            e_page.goto("http://edge.test/widget", wait_until="domcontentloaded")
            e_page.wait_for_selector("#messages .msg.gal .bubble")

            e_check = e_page.evaluate(
                """() => {
                    const msg = document.querySelector('#messages .msg.gal .bubble');
                    const codes = Array.from(msg.querySelectorAll('code.inline-code')).map(c => c.textContent);
                    const ems = Array.from(msg.querySelectorAll('em')).map(e => e.textContent);
                    const pres = Array.from(msg.querySelectorAll('pre code')).map(p => p.textContent);
                    return {codes, ems, pres, text: msg.innerText};
                }"""
            )
            assert "```text … ```" in e_check["codes"], f"Edge failed 4-backtick inline span: {e_check}"
            assert "```" in e_check["codes"], f"Edge failed ``` inline span: {e_check}"
            assert "`nested`" in e_check["codes"], f"Edge failed 2-backtick inline span: {e_check}"
            assert "scar.jsonl" in e_check["codes"], f"Edge inverted code/prose parity: {e_check}"
            assert not any("\n" in c for c in e_check["codes"]), f"Edge inline-code swallowed multiple lines: {e_check['codes']}"
            assert "N" in e_check["ems"] and "N+1" in e_check["ems"], f"Edge missed *N* italics: {e_check}"
            assert "bar and baz" not in e_check["ems"], f"Edge tore snake_case underscores into <em>: {e_check['ems']}"
            assert any("```python\nx = 1\n```" in b for b in e_check["pres"]), f"Edge closed 4-backtick fence early: {e_check['pres']}"

            # Simulate user clicking "Fix chunk_text" on Tower -> poll delivers settled pill AND running owner_turn!
            e_state["messages"].append(
                {"role": "usr", "text": "Fix chunk_text", "display_text": "Fix chunk_text", "time": "21:27"}
            )
            e_state["pills"] = {
                "active": None,
                "settled": [{"id": "pg_untagged_edge", "outcome": "chosen", "choice": "Fix chunk_text", "surface": "tower"}],
            }
            e_state["poll"] = {
                "type": "status",
                "approvals": [],
                "approvals_closed": [],
                "pills_active": None,
                "pills_settled": e_state["pills"]["settled"],
                "owner_turn": {"running": True, "surface": "tower", "turn_id": "turn_live_1"},
            }
            before_calls = e_state["history_calls"]
            e_page.evaluate("() => poll()")
            e_page.wait_for_function(
                "() => document.querySelectorAll('#messages .msg.usr').length === 1",
                timeout=3000,
            )
            assert e_state["history_calls"] > before_calls, "Edge did not immediately reload history on remote owner_turn start"
            assert e_page.locator("#messages .pills button.pill:not([disabled])").count() == 0
            status_txt = e_page.locator("#status-text").inner_text().upper()
            assert "WORKING" in status_txt and "TOWER" in status_txt, f"Expected WORKING · VIA TOWER on Edge, got {status_txt!r}"
        finally:
            browser.close()
