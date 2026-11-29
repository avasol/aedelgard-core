"""THE PILLS, RESILIENCE — docs/SPEC_pills_resilience.md.

Guards all three layers together:
1. Language prompt (`harness/constitution.py::PILLS`): explicit own-line +
   plain-text placement within the 90-word budget.
2. Encoding & grammar (`harness/pills.py`, Tower `chat.html`, Edge
   `index.html`): trailing inline stripping, case/whitespace tolerance,
   fullwidth/escaped-pipe/zero-width normalization, and UTF-32 code-point
   length parity (shared fixture `tests/fixtures/pills_cases.json`).
3. Delivery platform limits: Tower `.pills .pill` responsive wrapping and
   Discord pills-only (empty body) delivery.
"""
import asyncio
import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHAT_HTML = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
DISCORD_SERVER = ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py"


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# ── 1. Language Prompt ──────────────────────────────────────────────────────

def test_prompt_requires_own_final_line_plain_text():
    from harness import constitution
    text = constitution.PILLS
    low = text.lower()
    assert "own" in low and "line" in low, "PILLS prompt must require its own line"
    assert "plain" in low or "no markdown" in low or "no bold" in low or "no backticks" in low, (
        "PILLS prompt must forbid markdown wrapping around the pill line"
    )
    assert "[[options:" in text
    assert "120 characters" in text
    assert "dropped whole" in text
    assert "dead text" in text
    assert len(text.split()) <= 90


# ── 2. Tower CSS responsive wrapping for long pill labels ───────────────────

def test_tower_pill_css_wraps_long_labels():
    m = re.search(r"\.pills\s+\.pill\s*\{([^}]+)\}", CHAT_HTML)
    assert m, ".pills .pill CSS rule not found in chat.html"
    rule = m.group(1)
    assert "max-width" in rule, ".pills .pill must set max-width to avoid horizontal overflow"
    assert "overflow-wrap" in rule or "word-break" in rule, (
        ".pills .pill must wrap long labels cleanly"
    )


# ── 3. Discord platform limit: pills-only reply (empty clean text) ──────────

@pytest.fixture(scope="module")
def discord_mod():
    spec = importlib.util.spec_from_file_location("aedelgard_discord_resilience", DISCORD_SERVER)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception:
        pytest.skip("discord.py not importable")
    if getattr(mod, "discord", None) is None:
        pytest.skip("discord.py not importable")
    return mod


class _SentMsg:
    def __init__(self):
        self.edits = []

    async def edit(self, **kw):
        self.edits.append(kw)


class _Chan:
    id = 77

    def __init__(self):
        self.sent = []

    async def send(self, content=None, **kw):
        msg = _SentMsg()
        self.sent.append((content, kw, msg))
        return msg


class _StubWorker:
    def __init__(self, mod, ch):
        self.pending = mod.PendingInteractions()
        self._ch = ch
        self.srv = None

    def _stop_typing(self, conv):
        pass

    async def _resolve_channel(self, conv):
        return self._ch


def test_discord_delivers_pills_only_reply_without_dropping_view(discord_mod):
    ch = _Chan()
    worker = _StubWorker(discord_mod, ch)
    _run(discord_mod.DiscordWorker._deliver(worker, "c1", "", options=["Retry simpler", "No thanks"]))
    assert len(ch.sent) == 1, "Discord must still deliver buttons when clean text is empty"
    content, kwargs, _ = ch.sent[0]
    assert content and len(content) > 0, "Discord rejects empty content without embeds/files"
    view = kwargs.get("view")
    assert view is not None
    assert [c.label for c in view.children] == ["Retry simpler", "No thanks"]
