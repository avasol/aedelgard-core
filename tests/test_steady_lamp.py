"""THE STEADY LAMP & THE STILL (v0.21.8) — status that never jostles its
neighbors, /compress as /new's companion, and help placards in excruciating
detail (2026-07-16: 'a true annoyance... kept centered and
static... a /compress companion... little ? that explain what this does').
"""
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness.agent import GaladrielAgent as Agent  # noqa: E402
from tower.app import create_tower  # noqa: E402

TEMPLATE = (Path(__file__).resolve().parents[1] / "tower" / "templates"
            / "chat.html").read_text(encoding="utf-8")


def _fake_agent(messages):
    """A minimal stand-in carrying only what compress_history touches."""
    fake = MagicMock(spec=Agent)
    fake.conversations = {"tower": messages}
    fake.model = "test-model"
    fake._post_recovery_archive_tag = {}
    fake._output_ceiling_streak = {}
    fake._transcript_for_compress = (
        lambda m: Agent._transcript_for_compress(fake, m))
    fake._COMPRESS_SYSTEM = Agent._COMPRESS_SYSTEM
    block = SimpleNamespace(type="text", text="Distilled: the work so far.")
    fake.provider = SimpleNamespace(
        complete=AsyncMock(return_value=SimpleNamespace(content=[block])))
    return fake


def _msgs(n=6):
    out = []
    for i in range(n):
        out.append({"role": "user" if i % 2 == 0 else "assistant",
                    "content": f"turn {i}"})
    return out


# ── the still: compress_history ───────────────────────────────────────────

def test_compress_replaces_thread_with_summary_seed():
    fake = _fake_agent(_msgs(6))
    # The palace is REAL if left unpatched: archive_conversation writes to
    # ~/.mempalace and runs an actual mine, and its fire-and-forget
    # refresh task wedges asyncio.run's cleanup forever. (This exact line
    # hung two agent sessions for hours before it was mocked.)
    with patch("harness.palace.archive_conversation", new=AsyncMock()) as arc:
        res = asyncio.run(Agent.compress_history(fake, "tower"))
    arc.assert_awaited_once()
    assert res["compressed"] is True and res["archived_messages"] == 6
    seeded = fake.conversations["tower"]
    assert len(seeded) == 2
    assert seeded[0]["role"] == "user" and seeded[1]["role"] == "assistant"
    assert "[SYSTEM:COMPRESS]" in seeded[0]["content"]
    assert "Distilled: the work so far." in seeded[0]["content"]


def test_compress_refuses_short_threads():
    fake = _fake_agent(_msgs(2))
    res = asyncio.run(Agent.compress_history(fake, "tower"))
    assert res["compressed"] is False
    assert fake.conversations["tower"] == _msgs(2)  # untouched


def test_compress_leaves_thread_untouched_on_brain_failure():
    fake = _fake_agent(_msgs(6))
    fake.provider.complete = AsyncMock(side_effect=RuntimeError("no brain"))
    res = asyncio.run(Agent.compress_history(fake, "tower"))
    assert res["compressed"] is False and "no brain" in res["reason"]
    assert fake.conversations["tower"] == _msgs(6)  # summarize FIRST, cut never


def test_compress_empty_summary_is_a_no_op():
    fake = _fake_agent(_msgs(6))
    blk = SimpleNamespace(type="text", text="   ")
    fake.provider.complete = AsyncMock(
        return_value=SimpleNamespace(content=[blk]))
    res = asyncio.run(Agent.compress_history(fake, "tower"))
    assert res["compressed"] is False
    assert fake.conversations["tower"] == _msgs(6)


def test_transcript_names_tools_without_payloads():
    fake = MagicMock(spec=Agent)
    msgs = [{"role": "user", "content": "do the thing"},
            {"role": "assistant", "content": [
                {"type": "text", "text": "doing"},
                {"type": "tool_use", "name": "run_shell", "input": {"x": 1}}]},
            {"role": "user", "content": [
                {"type": "tool_result", "content": "A" * 999}]}]
    t = Agent._transcript_for_compress(fake, msgs)
    assert "[used tool: run_shell]" in t and "do the thing" in t
    assert "A" * 300 not in t  # payloads capped


# ── the API ───────────────────────────────────────────────────────────────

def _client(agent):
    return create_tower(agent=agent, scheduler=None).test_client()


def test_api_compress_returns_agent_verdict():
    agent = MagicMock()
    agent.compress_history = AsyncMock(
        return_value={"compressed": True, "archived_messages": 9,
                      "summary_chars": 400})
    r = _client(agent).post("/api/compress", json={"channel": "tower"})
    assert r.status_code == 200 and r.get_json()["compressed"] is True
    agent.compress_history.assert_awaited_once_with("tower")


def test_api_clear_survives_bodyless_post():
    # regression: request.json on a bare POST raised; silent parse now
    agent = MagicMock()
    r = _client(agent).post("/api/clear")
    assert r.status_code == 200
    agent.clear_history.assert_called_once_with("tower")


# ── the steady lamp + the placards ────────────────────────────────────────

def test_status_is_centered_in_a_flexible_slot():
    assert "text-align:center" in TEMPLATE.split(".keybar .status{", 1)[1] \
        .split("}", 1)[0]


def test_compress_button_and_both_placards_exist():
    # compressBtn and helpCompress removed from toolbar (v0.21.26); /compact still works via /compact slashie
    # helpClear, helpPop, compressBtn, helpCompress, clearBtn all removed (v0.21.26+)
    for gone in ('id="compressBtn"', 'id="helpCompress"', 'id="helpClear"',
                 'id="helpPop"', 'id="clearBtn"'):
        assert gone not in TEMPLATE, f"{gone} should be removed from toolbar"


def test_placard_orphan_js_is_gone():
    """The HELP placards could only display via helpClear/helpPop, whose HTML
    was removed in v0.21.26 (see test above). The orphaned JS survived as dead
    code whose unguarded getElementById('clearBtn').addEventListener threw at
    load and killed every menu listener wired after it (v0.22.1 wound).
    Guard that the orphan never returns without its elements."""
    assert "var HELP={" not in TEMPLATE
    assert "showHelp" not in TEMPLATE
    assert "getElementById('clearBtn')" not in TEMPLATE
