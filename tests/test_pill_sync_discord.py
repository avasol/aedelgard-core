"""Acceptance tests for Discord synced pill groups & pill_closed RPC."""
from __future__ import annotations

import asyncio
import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py"


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@pytest.fixture(scope="module")
def mod():
    pytest.importorskip("discord")
    spec = importlib.util.spec_from_file_location("aedelgard_discord_pill_sync", SERVER)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture(autouse=True)
def _disable_receipts(monkeypatch):
    monkeypatch.setenv("AEDELGARD_DISCORD_RECEIPTS", "0")


class _SentMsg:
    _seq = 1000

    def __init__(self, content=""):
        _SentMsg._seq += 1
        self.id = _SentMsg._seq
        self.content = content
        self.edits = []

    async def edit(self, **kw):
        if "content" in kw and kw["content"] is not None:
            self.content = kw["content"]
        self.edits.append(kw)


class _Chan:
    id = 777

    def __init__(self):
        self.sent = []

    async def send(self, content=None, **kw):
        msg = _SentMsg(content or "")
        self.sent.append((content, kw, msg))
        return msg


class _FakeWorker:
    def __init__(self, m, ch):
        self.pending = m.PendingInteractions()
        self._ch = ch
        self.notified = []
        self.typing = []
        self.srv = SimpleNamespace(
            notify=lambda method, params: self.notified.append((method, params))
        )

    def _start_typing(self, conv):
        self.typing.append(conv)

    def _stop_typing(self, conv):
        pass

    async def _resolve_channel(self, conv):
        return self._ch


def test_template_and_pill_view_support_legacy_and_grouped_ids(mod):
    assert re.fullmatch(mod.PILL_TEMPLATE, "pill:0")
    assert re.fullmatch(mod.PILL_TEMPLATE, "pill:3")
    m_grp = re.fullmatch(mod.PILL_TEMPLATE, "pill:grp_abc123:2")
    assert m_grp is not None
    assert m_grp.group("group") == "grp_abc123"
    assert m_grp.group("index") == "2"
    assert not re.fullmatch(mod.PILL_TEMPLATE, "approve:1")

    # Default (no group) preserves exact legacy custom_ids
    v_legacy = mod.pill_view(["Go", "Hold"], lambda *a: None)
    assert [c.custom_id for c in v_legacy.children] == ["pill:0", "pill:1"]

    # Grouped custom_ids include the pill_group_id
    v_grouped = mod.pill_view(["Go", "Hold"], lambda *a: None, pill_group_id="grp_abc123")
    assert [c.custom_id for c in v_grouped.children] == [
        "pill:grp_abc123:0",
        "pill:grp_abc123:1",
    ]


def test_pill_tap_params_includes_group_only_when_present(mod):
    legacy = mod.pill_tap_params("77", 101, "Operator", "Go", 555)
    assert "pill_group_id" not in legacy

    grouped = mod.pill_tap_params("77", 101, "Operator", "Go", 555, pill_group_id="grp_99")
    assert grouped["pill_group_id"] == "grp_99"
    assert grouped["text"] == "Go"


def test_orphan_tap_extracts_group_id_from_custom_id(mod):
    row = SimpleNamespace(
        children=[
            SimpleNamespace(custom_id="pill:grp_xyz:0", label="Merge"),
            SimpleNamespace(custom_id="pill:grp_xyz:1", label="Wait"),
        ]
    )
    msg = SimpleNamespace(id=444, components=[row])
    resp = SimpleNamespace(views=[])

    async def _edit_msg(**kw):
        resp.views.append(kw.get("view"))

    resp.edit_message = _edit_msg
    inter = SimpleNamespace(
        response=resp,
        user=SimpleNamespace(id=202, display_name="Operator"),
        message=msg,
        channel_id=777,
    )
    ch = _Chan()
    w = _FakeWorker(mod, ch)
    _run(mod.handle_orphan_pill_tap(w, inter, "pill:grp_xyz:1"))
    assert len(w.notified) == 1
    method, payload = w.notified[0]
    assert method == "message"
    assert payload["text"] == "Wait"
    assert payload["pill_group_id"] == "grp_xyz"


def test_deliver_tracks_group_and_pill_closed_retires_buttons(mod):
    ch = _Chan()
    w = _FakeWorker(mod, ch)

    _run(
        mod.DiscordWorker._deliver(
            w, "777", "Ready to ship?", options=["Ship", "Hold"], pill_group_id="grp_ship1"
        )
    )
    assert len(ch.sent) == 1
    _, kw, sent_msg = ch.sent[0]
    assert "view" in kw and kw["view"] is not None
    assert [c.custom_id for c in kw["view"].children] == [
        "pill:grp_ship1:0",
        "pill:grp_ship1:1",
    ]
    assert sent_msg.id in w._live_pill_ids

    # Settled on another surface (tower) -> removes view and notes choice + surface
    _run(
        mod.DiscordWorker._pill_closed(
            w,
            {
                "id": "grp_ship1",
                "outcome": "chosen",
                "choice": "Ship",
                "surface": "tower",
            },
        )
    )
    assert sent_msg.edits
    assert sent_msg.edits[-1].get("view") is None
    assert "Ship" in sent_msg.content and "tower" in sent_msg.content
    assert sent_msg.id not in w._live_pill_ids


def test_pill_closed_freeform_clears_view_without_choice_suffix(mod):
    ch = _Chan()
    w = _FakeWorker(mod, ch)
    _run(
        mod.DiscordWorker._deliver(
            w, "777", "Pick an option", options=["A", "B"], pill_group_id="grp_free1"
        )
    )
    sent_msg = ch.sent[0][2]
    original_content = sent_msg.content

    _run(
        mod.DiscordWorker._pill_closed(
            w,
            {"id": "grp_free1", "outcome": "freeform", "choice": None, "surface": "edge"},
        )
    )
    assert sent_msg.edits
    assert sent_msg.edits[-1].get("view") is None
    assert sent_msg.content == original_content


def test_server_main_registers_pill_closed_handler():
    src = SERVER.read_text(encoding="utf-8")
    assert '@srv.on("pill_closed")' in src
