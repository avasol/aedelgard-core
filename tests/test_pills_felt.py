"""THE PILLS, FELT — F1 (docs/SPEC_pills_felt.md)."""
import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py"


def run(c):
    return asyncio.new_event_loop().run_until_complete(c)


@pytest.fixture(scope="module")
def m():
    spec = importlib.util.spec_from_file_location("aedelgard_discord_felt", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Resp:
    def __init__(self):
        self.views = []

    async def edit_message(self, **kw):
        self.views.append(kw.get("view"))


def _interaction(msg=None):
    return SimpleNamespace(response=_Resp(), user=SimpleNamespace(id=237, display_name="Ada"),
                           message=msg or SimpleNamespace(id=999))


def test_tapped_button_turns_success_others_stay_secondary(m):
    taps = []

    async def on_tap(i, label):
        taps.append(label)
    v = m.pill_view(["go", "hold"], on_tap)
    go, hold = v.children
    inter = _interaction()
    run(go.callback(inter))
    assert taps == ["go"]
    assert go.style == m.discord.ButtonStyle.success
    assert hold.style == m.discord.ButtonStyle.secondary
    assert go.disabled and hold.disabled
    assert inter.response.views == [v]


class _Worker:
    def __init__(self):
        self.notified, self.typing = [], []
        self.srv = SimpleNamespace(notify=lambda method, params: self.notified.append((method, params)))

    def _start_typing(self, conv):
        self.typing.append(conv)


def test_tap_starts_typing_and_marks_received(m, monkeypatch):
    marked = []

    async def fake_mark(message):
        marked.append(message.id)
    monkeypatch.setattr(m, "mark_received", fake_mark)
    monkeypatch.setattr(m, "receipts_enabled", lambda: True)
    w = _Worker()
    run(m._pill_tap_handler(w, "c1")(_interaction(), "go"))
    assert w.notified and w.notified[0][0] == "message" and w.notified[0][1]["text"] == "go"
    assert w.typing == ["c1"]
    assert marked == [999]


def test_receipts_off_still_types(m, monkeypatch):
    marked = []

    async def fake_mark(message):
        marked.append(message.id)
    monkeypatch.setattr(m, "mark_received", fake_mark)
    monkeypatch.setattr(m, "receipts_enabled", lambda: False)
    w = _Worker()
    run(m._pill_tap_handler(w, "c1")(_interaction(), "go"))
    assert w.typing == ["c1"] and marked == []


def test_feedback_failures_never_raise(m, monkeypatch):
    async def boom_mark(message):
        raise RuntimeError("no perms")
    monkeypatch.setattr(m, "mark_received", boom_mark)
    monkeypatch.setattr(m, "receipts_enabled", lambda: True)
    w = _Worker()

    def boom_typing(conv):
        raise RuntimeError("loop gone")
    w._start_typing = boom_typing
    run(m._pill_tap_handler(w, "c1")(_interaction(), "go"))   # must not raise
    assert w.notified                                          # the tap still reached the body
