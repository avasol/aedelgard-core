"""THE PILLS, core + Discord — docs/SPEC_pills.md P1–P3."""
import asyncio
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads((ROOT / "tests" / "fixtures" / "pills_cases.json").read_text(encoding="utf-8"))
SERVER = ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py"


def run(c):
    return asyncio.new_event_loop().run_until_complete(c)


# ── P1 ──────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_split_matches_fixture(case):
    from harness import pills
    clean, options = pills.split(case["text"])
    assert clean == case["clean"]
    assert options == case["options"]


@pytest.mark.parametrize("bad", [None, 3, b"x", ["[[options: A]]"]])
def test_split_never_raises(bad):
    from harness import pills
    assert pills.split(bad) == (bad, [])


# ── P2 ──────────────────────────────────────────────────────────────────────

def test_article_exists_and_is_short():
    from harness import constitution
    assert "pills" in constitution.ARTICLE_IDS
    assert "[[options:" in constitution.PILLS
    assert len(constitution.PILLS.split()) <= 90


def test_article_rides_after_toolbelt():
    src = (ROOT / "harness" / "memory.py").read_text(encoding="utf-8")
    assert "# The Constitution — The Pills" in src
    assert src.index("The Constitution — The Toolbelt") < src.index("The Constitution — The Pills")


# ── P3: the channel host ────────────────────────────────────────────────────

def _host(sent):
    from harness.channel_host import ChannelHost
    h = ChannelHost.__new__(ChannelHost)

    async def request(method, params):
        sent.append((method, params))
        return {"ok": True}
    h.request = request
    return h


def test_host_strips_line_and_sends_options(monkeypatch):
    monkeypatch.delenv("AEDELGARD_PILLS", raising=False)
    sent = []
    ok = run(_host(sent)._send("c1", "Done.\n[[options: Release | Fix]]\n\n🟠 **Your move**"))
    assert ok is True
    method, params = sent[0]
    assert method == "deliver"
    assert params["text"] == "Done.\n\n🟠 **Your move**"
    assert params["options"] == ["Release", "Fix"]


def test_host_without_pills_is_unchanged(monkeypatch):
    monkeypatch.delenv("AEDELGARD_PILLS", raising=False)
    sent = []
    run(_host(sent)._send("c1", "plain", reply_to="42"))
    assert sent[0][1] == {"conv": "c1", "text": "plain", "reply_to": "42"}


def test_host_kill_switch(monkeypatch):
    monkeypatch.setenv("AEDELGARD_PILLS", "0")
    sent = []
    run(_host(sent)._send("c1", "Done.\n[[options: A]]"))
    assert sent[0][1] == {"conv": "c1", "text": "Done.\n[[options: A]]"}


# ── P3: Discord ─────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def m():
    spec = importlib.util.spec_from_file_location("aedelgard_discord_pills", SERVER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class SentMsg:
    def __init__(self):
        self.edits = []

    async def edit(self, **kw):
        self.edits.append(kw)


class Chan:
    id = 77

    def __init__(self):
        self.sent = []

    def get_partial_message(self, mid):
        return SentMsg()

    async def send(self, content=None, **kw):
        msg = SentMsg()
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


def _labels(view):
    return [c.label for c in view.children]


def test_pill_view_buttons(m):
    v = m.pill_view(["Release", "Fix"], lambda *a: None)
    assert _labels(v) == ["Release", "Fix"]
    assert all(c.custom_id.startswith("pill:") for c in v.children)


def test_deliver_puts_view_on_last_chunk_only(m, monkeypatch):
    monkeypatch.setattr(m, "chunk_text", lambda t: ["one", "two"])
    ch = Chan()
    s = _Self(m, ch)
    run(m.DiscordWorker._deliver(s, "c1", "x", options=["Release", "Fix"]))
    assert "view" not in ch.sent[0][1]
    assert _labels(ch.sent[1][1]["view"]) == ["Release", "Fix"]


def test_deliver_without_options_sends_no_view(m):
    ch = Chan()
    run(m.DiscordWorker._deliver(_Self(m, ch), "c1", "hi"))
    assert "view" not in ch.sent[0][1]


def test_next_message_clears_previous_pills(m):
    ch = Chan()
    s = _Self(m, ch)
    run(m.DiscordWorker._deliver(s, "c1", "first", options=["A"]))
    first_msg = ch.sent[0][2]
    run(m.DiscordWorker._deliver(s, "c1", "second"))
    assert {"view": None} in first_msg.edits


def test_deliver_passes_options_from_params(m):
    seen = {}

    class W:
        connected = True

        def _submit(self, coro):
            coro.close()

        async def _deliver(self, conv, text, attachments=None, reply_to=None, options=None):
            seen["options"] = options
    w = W()
    # call the real deliver with a recording _deliver
    orig = m.DiscordWorker._deliver
    try:
        def submit(coro):
            run(coro)
        w._submit = submit
        assert m.DiscordWorker.deliver(w, {"conv": "c1", "text": "t", "options": ["A", "B"]}) == {"ok": True}
    finally:
        assert m.DiscordWorker._deliver is orig
    assert seen["options"] == ["A", "B"]


def test_tap_params(m):
    p = m.pill_tap_params("c1", 237, "Ada", "Release", 999)
    assert p == {"conv": "c1", "sender": "237", "sender_name": "Ada",
                 "text": "Release", "message_id": "999"}
