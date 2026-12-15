"""EDGE on the Tower (SPEC_edge.md §3, E1). Planner-written, protected.

The desk widget (avasol/xeneon-edge-companion, Edge Protocol v1.1) talks to
/api/edge/*. Every route needs the Edge token in the X-Edge-Token header (never
the query string); file links carry their own signature instead. The origin
gate lets /api/edge/* through only with a valid token. Edge is a channel on
the hub, shows the owner's main conversation ('tower'), and reads approvals
from the same registry the app's chat window uses, so a card settled anywhere
closes everywhere. The Lodge mints and replaces the token.
"""
import asyncio
import json
import threading
import time
from unittest.mock import MagicMock

import pytest

from harness import edge as edge_core, ui_approval
from harness.channels import ChannelHub

TOK = "k" * 43
H = {"X-Edge-Token": TOK}
XSITE = {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}


@pytest.fixture()
def loop():
    lp = asyncio.new_event_loop()
    t = threading.Thread(target=lp.run_forever, daemon=True)
    t.start()
    yield lp
    lp.call_soon_threadsafe(lp.stop)


def _agent(items=None, reply="final answer", events=()):
    agent = MagicMock(conversations={})
    agent.channels = ChannelHub()
    agent.last_usage = {}
    agent.journal.read_day = lambda day: list(items or [])
    calls = []

    async def respond(content, channel_id=None, progress=None, turn_id=None, **kw):
        calls.append({"content": content, "channel_id": channel_id})
        for ev in events:
            if progress:
                progress(dict(ev))
        return reply
    agent.respond = respond
    agent._calls = calls
    return agent


@pytest.fixture()
def make(tmp_path, monkeypatch, loop):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setattr(ui_approval, "_closed", {})   # outcomes from other tests

    def _make(agent=None, token=TOK, with_loop=True):
        from tower.app import create_tower
        agent = agent or _agent()
        sched = MagicMock()
        sched._loop = loop if with_loop else None
        app = create_tower(agent=agent, scheduler=sched)
        app.edge.saver = lambda tok: None          # no keyring in tests
        if token:
            app.edge.set_token(token)
        app.edge.media_dirs = [tmp_path / "media"]
        app.edge.trace_dir = tmp_path / "trace"
        (tmp_path / "media").mkdir(exist_ok=True)
        return app, agent
    return _make


def _sse(resp):
    out = []
    for line in resp.get_data(as_text=True).splitlines():
        if line.startswith("data: "):
            out.append(json.loads(line[6:]))
    return out


GATED = [
    ("GET", "/api/edge/hello"), ("GET", "/api/edge/history"), ("GET", "/api/edge/poll"),
    ("GET", "/api/edge/status"), ("POST", "/api/edge/new"), ("POST", "/api/edge/stream"),
    ("POST", "/api/edge/turn/1/ack"), ("POST", "/api/edge/trace"),
    ("POST", "/api/edge/approve/x/yes"), ("POST", "/api/edge/approval/x/seen"),
]


# ── the token ────────────────────────────────────────────────────────

@pytest.mark.parametrize("method,path", GATED)
def test_routes_refuse_without_token_and_stay_cors_readable(make, method, path):
    app, _ = make()
    c = app.test_client()
    for headers in ({}, {"X-Edge-Token": "wrong"}):
        r = c.open(path, method=method, headers=headers, json={})
        assert r.status_code == 403, (path, headers)
        assert r.headers.get("Access-Control-Allow-Origin") == "*"


@pytest.mark.parametrize("method,path", GATED)
def test_preflight_lists_exactly_the_widget_headers(make, method, path):
    app, _ = make()
    r = app.test_client().open(path, method="OPTIONS")
    assert r.status_code == 204
    allowed = {h.strip().lower() for h in r.headers["Access-Control-Allow-Headers"].split(",")}
    assert {"x-edge-token", "content-type"} <= allowed
    assert allowed <= {"x-edge-token", "content-type", "x-edge-boot"}


def test_token_in_query_string_refused(make):
    app, _ = make()
    assert app.test_client().get("/api/edge/hello?token=" + TOK).status_code == 403


def test_no_token_configured_refuses_everything(make):
    app, _ = make(token=None)
    assert app.test_client().get("/api/edge/hello", headers={"X-Edge-Token": ""}).status_code == 403


def test_hello(make):
    app, _ = make()
    j = app.test_client().get("/api/edge/hello", headers=H).get_json()
    assert j["protocol"] == "1.1"
    assert {"chat", "stream", "approvals", "push", "status", "new"} <= set(j["features"])
    assert j["skin"] == "aedelgard"


# ── the origin gate ──────────────────────────────────────────────────

def test_cross_site_edge_post_needs_the_token(make):
    app, agent = make()
    c = app.test_client()
    assert c.post("/api/edge/new", headers=XSITE).status_code == 403
    assert c.post("/api/edge/new", headers={**XSITE, "X-Edge-Token": "wrong"}).status_code == 403
    assert c.post("/api/edge/new", headers={**XSITE, **H}).status_code == 200


def test_edge_token_opens_nothing_outside_edge(make):
    app, _ = make()
    c = app.test_client()
    assert c.post("/api/clear", headers={**XSITE, **H}, json={}).status_code == 403
    assert c.post("/api/lodge/edge/token", headers={**XSITE, **H}).status_code == 403


# ── conversation ─────────────────────────────────────────────────────

def test_history_is_the_main_conversation(make):
    items = [
        {"ts": "1", "channel": "tower", "role": "user", "content": "old"},
        {"ts": "2", "channel": "tower", "role": "event", "content": "[conversation cleared]"},
        {"ts": "3", "channel": "tower", "role": "user", "content": "hi"},
        {"ts": "4", "channel": "elsewhere", "role": "user", "content": "not mine"},
        {"ts": "5", "channel": "tower", "role": "assistant", "content": "hello there"},
        {"ts": "6", "channel": "tower", "role": "event", "content": "[context trimmed]"},
    ]
    app, _ = make(agent=_agent(items=items))
    msgs = app.test_client().get("/api/edge/history", headers=H).get_json()["messages"]
    assert [(m["role"], m["text"]) for m in msgs] == [("usr", "hi"), ("gal", "hello there")]
    assert all("display_text" in m and "time" in m for m in msgs)


def test_history_caps_at_forty(make):
    items = [{"ts": f"{i:04d}", "channel": "tower", "role": "user", "content": f"m{i}"} for i in range(100)]
    app, _ = make(agent=_agent(items=items))
    msgs = app.test_client().get("/api/edge/history", headers=H).get_json()["messages"]
    assert len(msgs) == 40 and msgs[-1]["text"] == "m99"


def test_stream_runs_a_turn_in_the_main_conversation(make):
    events = [{"type": "tool_start", "name": "palace_search"}, {"type": "text", "text": "thinking aloud"}]
    app, agent = make(agent=_agent(events=events))
    c = app.test_client()
    r = c.post("/api/edge/stream", headers=H, json={"message": "hello"})
    assert r.status_code == 200 and r.mimetype == "text/event-stream"
    assert r.headers.get("Access-Control-Allow-Origin") == "*"
    evs = _sse(r)
    assert evs[0]["t"] == "turn" and isinstance(evs[0]["v"], int)
    assert {"t": "progress", "v": "palace_search"} in evs
    assert evs[-1]["t"] == "done" and evs[-1]["v"] == "final answer" and "display_v" in evs[-1]
    assert agent._calls[0]["channel_id"] == "tower" and agent._calls[0]["content"] == "hello"
    turn = evs[0]["v"]
    p = c.get("/api/edge/poll", headers=H).get_json()
    assert turn in p["edge_turns"]["done"] and turn in p["edge_turns"]["unacked"]
    assert c.post(f"/api/edge/turn/{turn}/ack", headers=H).status_code == 200
    assert c.get("/api/edge/poll", headers=H).get_json()["edge_turns"]["unacked"] == []
    assert c.post("/api/edge/turn/999/ack", headers=H).status_code == 404


def test_stream_error_is_an_error_event_and_ends_the_turn(make):
    agent = _agent()

    async def boom(*a, **k):
        raise RuntimeError("provider down")
    agent.respond = boom
    app, _ = make(agent=agent)
    evs = _sse(app.test_client().post("/api/edge/stream", headers=H, json={"message": "x"}))
    assert evs[0]["t"] == "turn" and evs[-1]["t"] == "error" and evs[-1]["v"]
    assert evs[0]["v"] in app.test_client().get("/api/edge/poll", headers=H).get_json()["edge_turns"]["done"]


def test_stream_guards(make):
    app, _ = make()
    c = app.test_client()
    assert c.post("/api/edge/stream", headers=H, json={"message": "  "}).status_code == 400
    assert c.post("/api/edge/stream", headers=H, json={"message": "x" * 200001}).status_code == 400
    app2, _ = make(with_loop=False)
    assert app2.test_client().post("/api/edge/stream", headers=H, json={"message": "x"}).status_code == 503


def test_new_clears_the_main_conversation(make):
    app, agent = make()
    assert app.test_client().post("/api/edge/new", headers=H).status_code == 200
    agent.clear_history.assert_called_with("tower")


def test_status_report(make, monkeypatch):
    from harness import commands
    monkeypatch.setattr(commands, "run", lambda name, args, ctx, cmds=None: {"kind": "text", "text": "all well"} if name == "status" else {})
    app, _ = make()
    j = app.test_client().get("/api/edge/status", headers=H).get_json()
    assert j["report"] == "all well"
    assert j["pill_label_max"] == 500                     # harness/pills.py label_max default
    monkeypatch.setenv("AEDELGARD_PILL_LABEL_MAX", "90")
    j = app.test_client().get("/api/edge/status", headers=H).get_json()
    assert j["pill_label_max"] == 90                      # the Edge widget reads the body's number


# ── push + the channel ───────────────────────────────────────────────

def test_poll_empty_is_204(make):
    app, _ = make()
    assert app.test_client().get("/api/edge/poll", headers=H).status_code == 204


def test_edge_is_a_channel_on_the_hub(make, loop):
    app, agent = make()
    ch = [c for c in agent.channels._channels if c.name == "edge"]
    assert len(ch) == 1
    edge_ch = ch[0]
    assert edge_ch.connected() is False           # no widget has polled yet
    c = app.test_client()
    c.get("/api/edge/poll", headers=H)
    assert edge_ch.connected() is True
    ok = asyncio.run_coroutine_threadsafe(edge_ch.deliver("Good morning"), loop).result(5)
    assert ok is True
    j = c.get("/api/edge/poll", headers=H).get_json()
    assert j["message"] == "Good morning" and j["approvals"] == [] and j["approvals_closed"] == []


def test_widget_gone_quiet_is_not_connected(make, monkeypatch):
    app, agent = make()
    edge_ch = [c for c in agent.channels._channels if c.name == "edge"][0]
    app.test_client().get("/api/edge/poll", headers=H)
    real = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: real() + 120)
    assert edge_ch.connected() is False


# ── approvals: one registry, every surface ───────────────────────────

def _start_gate(loop, command="git push"):
    seen = {}
    ready = threading.Event()

    async def emit(**ev):
        if ev["type"] == "approval_request":
            seen["id"] = ev["approval_id"]
            ready.set()
    fut = asyncio.run_coroutine_threadsafe(ui_approval.request_approval_outcome(command, "red", emit), loop)
    assert ready.wait(5)
    return seen["id"], fut


def test_approval_card_settled_on_edge(make, loop):
    app, _ = make()
    c = app.test_client()
    aid, fut = _start_gate(loop)
    p = c.get("/api/edge/poll", headers=H).get_json()
    assert {"id": aid, "command": "git push"} in p["approvals"]
    assert c.post(f"/api/edge/approval/{aid}/seen", headers=H).status_code == 200
    assert c.post(f"/api/edge/approve/{aid}/yes", headers=H).status_code == 200
    assert fut.result(5) == "allowed"
    closed = c.get("/api/edge/poll", headers=H).get_json()["approvals_closed"]
    assert {"id": aid, "outcome": "approved", "surface": "edge"} in closed
    assert c.post(f"/api/edge/approve/{aid}/yes", headers=H).status_code == 404
    assert c.post(f"/api/edge/approval/{aid}/seen", headers=H).status_code == 404


def test_approval_refused_on_edge(make, loop):
    app, _ = make()
    aid, fut = _start_gate(loop)
    assert app.test_client().post(f"/api/edge/approve/{aid}/no", headers=H).status_code == 200
    assert fut.result(5) == "denied"


def test_approval_settled_in_the_chat_window_closes_on_edge(make, loop):
    app, _ = make()
    c = app.test_client()
    aid, fut = _start_gate(loop)
    assert c.post(
        f"/api/approval/{aid}",
        json={"allow": False},
        headers={"X-Aedelgard-Approval-Token": app.config["APPROVAL_TOKEN"]},
    ).status_code == 200
    assert fut.result(5) == "denied"
    assert {"id": aid, "outcome": "denied", "surface": "tower"} in c.get("/api/edge/poll", headers=H).get_json()["approvals_closed"]


def test_channel_approval_shows_on_edge_and_in_chat_window(make, loop):
    app, agent = make()
    c = app.test_client()
    c.get("/api/edge/poll", headers=H)            # a widget is present
    fut = asyncio.run_coroutine_threadsafe(agent.channels.request_approval("rm -rf build", "red"), loop)
    deadline = time.time() + 5
    while time.time() < deadline and not ui_approval.pending():
        time.sleep(0.02)
    pend = c.get("/api/approvals").get_json()["pending"]
    assert pend and pend[-1]["command"] == "rm -rf build"
    aid = pend[-1]["approval_id"]
    assert c.post(f"/api/edge/approve/{aid}/yes", headers=H).status_code == 200
    assert fut.result(5) is True


# ── signed files ─────────────────────────────────────────────────────

def test_signed_file_served_without_token_header(make, tmp_path):
    app, _ = make()
    (tmp_path / "media" / "sun.png").write_bytes(b"\x89PNG\r\n\x1a\nxx")
    s = edge_core.sign_file(TOK, "sun.png", now=time.time())
    c = app.test_client()
    r = c.get("/api/edge/file/" + s)
    assert r.status_code == 200 and r.data.startswith(b"\x89PNG")
    assert c.get("/api/edge/file/" + edge_core.sign_file(TOK, "sun.png", now=time.time() - 90000)).status_code == 403
    assert c.get("/api/edge/file/" + s[:-3] + "AAA").status_code == 403
    assert c.get("/api/edge/file/" + edge_core.sign_file(TOK, "missing.png", now=time.time())).status_code == 404
    app.edge.set_token("z" * 43)
    assert c.get("/api/edge/file/" + s).status_code == 403          # a new token voids old links


def test_file_url_helper(make):
    app, _ = make()
    url = app.edge.file_url("sun.png")
    assert url.startswith("/api/edge/file/") and TOK not in url


# ── trace ────────────────────────────────────────────────────────────

def test_trace_written(make, tmp_path):
    app, _ = make()
    c = app.test_client()
    r = c.post("/api/edge/trace", headers=H, json={"boot": "b1", "version": "1.3.44", "events": [{"ev": "boot"}]})
    assert r.status_code == 200 and r.get_json()["written"] == 1
    files = list((tmp_path / "trace").glob("*.jsonl"))
    assert len(files) == 1 and '"ev": "boot"' in files[0].read_text(encoding="utf-8")
    assert c.post("/api/edge/trace", headers=H, json={"events": "x"}).status_code == 400


# ── the Lodge mints the token ────────────────────────────────────────

def test_lodge_mints_and_replaces_the_token(make):
    app, _ = make(token=None)
    saved = []
    app.edge.saver = saved.append
    c = app.test_client()
    assert c.get("/api/lodge/edge").get_json()["configured"] is False
    t1 = c.post("/api/lodge/edge/token").get_json()["token"]
    assert len(t1) >= 40 and saved == [t1]
    state = c.get("/api/lodge/edge").get_json()
    assert state["configured"] is True and t1 not in json.dumps(state)
    assert c.get("/api/edge/hello", headers={"X-Edge-Token": t1}).status_code == 200
    t2 = c.post("/api/lodge/edge/token").get_json()["token"]
    assert t2 != t1
    assert c.get("/api/edge/hello", headers={"X-Edge-Token": t1}).status_code == 403
    assert c.get("/api/edge/hello", headers={"X-Edge-Token": t2}).status_code == 200


def test_lodge_token_refuses_cross_site(make):
    app, _ = make(token=None)
    assert app.test_client().post("/api/lodge/edge/token", headers=XSITE).status_code == 403
