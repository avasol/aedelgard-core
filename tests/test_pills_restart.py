"""docs/SPEC_convoy3.md S2 — pill buttons still answer after a body restart."""
import asyncio
import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py"


def run(c):
    return asyncio.new_event_loop().run_until_complete(c)


@pytest.fixture(scope="module")
def m():
    spec = importlib.util.spec_from_file_location("aedelgard_discord_restart", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def _no_receipts(monkeypatch):
    monkeypatch.setenv("AEDELGARD_DISCORD_RECEIPTS", "0")


def _message(mid=999, labels=("go", "hold")):
    row = SimpleNamespace(children=[SimpleNamespace(custom_id=f"pill:{i}", label=l)
                                    for i, l in enumerate(labels)])
    return SimpleNamespace(id=mid, components=[row])


class _Resp:
    def __init__(self):
        self.views = []

    async def edit_message(self, **kw):
        self.views.append(kw.get("view"))


def _interaction(msg):
    return SimpleNamespace(response=_Resp(), user=SimpleNamespace(id=237, display_name="Ada"),
                           message=msg, channel_id=77)


class _Worker:
    def __init__(self):
        self.notified, self.typing = [], []
        self.srv = SimpleNamespace(notify=lambda method, params: self.notified.append((method, params)))

    def _start_typing(self, conv):
        self.typing.append(conv)


def test_template_matches_old_and_new_ids(m):
    assert re.fullmatch(m.PILL_TEMPLATE, "pill:0")
    assert re.fullmatch(m.PILL_TEMPLATE, "pill:12")
    assert not re.fullmatch(m.PILL_TEMPLATE, "approve:1")
    assert issubclass(m.PillButton, m.discord.ui.DynamicItem)


def test_live_buttons_keep_their_ids(m):
    v = m.pill_view(["go", "hold"], lambda *a: None)
    assert [c.custom_id for c in v.children] == ["pill:0", "pill:1"]


def test_label_from_message(m):
    msg = _message()
    assert m.pill_label_from_message(msg, "pill:1") == "hold"
    assert m.pill_label_from_message(msg, "pill:5") is None
    assert m.pill_label_from_message(SimpleNamespace(id=1, components=[]), "pill:0") is None
    assert m.pill_label_from_message(None, "pill:0") is None


def test_orphan_tap_rides_the_ordinary_path(m):
    w = _Worker()
    inter = _interaction(_message())
    run(m.handle_orphan_pill_tap(w, inter, "pill:1"))
    assert w.notified == [("message", m.pill_tap_params("77", 237, "Ada", "hold", 999))]
    assert w.typing == ["77"]


def test_orphan_tap_disables_and_marks_the_tapped_one(m):
    w = _Worker()
    inter = _interaction(_message())
    run(m.handle_orphan_pill_tap(w, inter, "pill:1"))
    assert len(inter.response.views) == 1
    view = inter.response.views[0]
    assert [c.label for c in view.children] == ["go", "hold"]
    assert all(c.disabled for c in view.children)
    styles = [c.style for c in view.children]
    assert styles == [m.discord.ButtonStyle.secondary, m.discord.ButtonStyle.success]


def test_live_message_is_left_to_its_view(m):
    w = _Worker()
    w._live_pill_ids = {999}
    inter = _interaction(_message())
    run(m.handle_orphan_pill_tap(w, inter, "pill:0"))
    assert w.notified == [] and w.typing == [] and inter.response.views == []


def test_unknown_button_does_nothing_and_never_raises(m):
    w = _Worker()
    inter = _interaction(_message())
    run(m.handle_orphan_pill_tap(w, inter, "pill:9"))
    assert w.notified == [] and inter.response.views == []


def test_failures_never_raise(m):
    class Boom:
        async def edit_message(self, **kw):
            raise RuntimeError("discord said no")
    w = _Worker()
    w.srv = SimpleNamespace(notify=lambda *a: (_ for _ in ()).throw(RuntimeError("pipe")))
    inter = _interaction(_message())
    inter.response = Boom()
    run(m.handle_orphan_pill_tap(w, inter, "pill:0"))


def test_dynamic_item_delegates_to_the_bound_worker(m, monkeypatch):
    w = _Worker()
    monkeypatch.setattr(m.PillButton, "worker", w, raising=False)
    inter = _interaction(_message())
    button = m.discord.ui.Button(label="hold", custom_id="pill:1")
    item = run(m.PillButton.from_custom_id(inter, button, re.fullmatch(m.PILL_TEMPLATE, "pill:1")))
    assert item.custom_id == "pill:1"
    run(item.callback(inter))
    assert [p["text"] for _, p in w.notified] == ["hold"]


class _SentMsg:
    _n = 500

    def __init__(self):
        _SentMsg._n += 1
        self.id = _SentMsg._n
        self.edits = []

    async def edit(self, **kw):
        self.edits.append(kw)


class _Chan:
    id = 77

    def __init__(self):
        self.sent = []

    def get_partial_message(self, mid):
        return _SentMsg()

    async def send(self, content=None, **kw):
        msg = _SentMsg()
        self.sent.append((content, kw, msg))
        return msg


class _Self:
    def __init__(self, m, ch):
        self.pending = m.PendingInteractions()
        self._ch = ch
        self.srv = None

    def _stop_typing(self, conv):
        pass

    async def _resolve_channel(self, conv):
        return self._ch


def test_deliver_records_live_pill_messages(m):
    ch = _Chan()
    s = _Self(m, ch)
    run(m.DiscordWorker._deliver(s, "77", "pick", options=["go", "hold"]))
    run(m.DiscordWorker._deliver(s, "77", "plain"))
    pill_msg, plain_msg = ch.sent[0][2], ch.sent[1][2]
    assert pill_msg.id in s._live_pill_ids
    assert plain_msg.id not in s._live_pill_ids


def test_client_registers_the_dynamic_item():
    src = SERVER.read_text(encoding="utf-8")
    assert "add_dynamic_items(PillButton)" in src
    assert "PillButton.worker = " in src
