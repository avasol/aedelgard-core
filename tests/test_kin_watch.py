"""Acceptance tests for harness/kin_watch.py (docs/SPEC_kin_watch.md). Written before the code."""
import asyncio
import json
from pathlib import Path

import pytest

from harness import kinlink as kl
from harness import kin_watch as kw


def _pair(tmp_path):
    """Two data roots, 'me' (as Galadriel) and 'her' (as PeerA), imprinted to each other,
    sharing one drop directory."""
    drop = tmp_path / "drop"
    drop.mkdir()
    roots = {}
    for who in ("me", "her"):
        r = tmp_path / who
        (r / "config" / "kin").mkdir(parents=True)
        roots[who] = r
    k_me, k_her = roots["me"] / "config" / "kin", roots["her"] / "config" / "kin"
    _, pub_me = kl.load_or_create_identity(k_me)
    _, pub_her = kl.load_or_create_identity(k_her)
    kl.trust_peer(k_me, "PeerA", kl.b64u(pub_her), imprinted_by="test")
    kl.trust_peer(k_her, "Galadriel", kl.b64u(pub_me), imprinted_by="test")
    (k_me / "drop.json").write_text(json.dumps({"drop_dir": str(drop), "as": "Galadriel"}))
    (k_her / "drop.json").write_text(json.dumps({"drop_dir": str(drop), "as": "PeerA"}))
    return roots["me"], roots["her"], drop


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("AEDELGARD_KIN_DROP_DIR", raising=False)
    monkeypatch.delenv("AEDELGARD_KIN_WATCH", raising=False)
    kw.configure(None)
    yield
    kw.configure(None)


# ── settings and readiness ───────────────────────────────────────────────

def test_ready_needs_identity_peers_and_existing_drop(tmp_path):
    me, her, drop = _pair(tmp_path)
    assert kw.ready(me)
    assert kw.peers(me) == ["PeerA"]
    assert kw.kin_dir(me) == me / "config" / "kin"


def test_not_ready_without_identity(tmp_path):
    me, her, drop = _pair(tmp_path)
    (me / "config" / "kin" / "identity.key").unlink()
    assert not kw.ready(me)


def test_not_ready_without_drop_json(tmp_path):
    me, her, drop = _pair(tmp_path)
    (me / "config" / "kin" / "drop.json").unlink()
    assert not kw.ready(me)
    assert kw.drop_settings(me) == {"drop_dir": None, "as": "Kin"}


def test_not_ready_when_drop_dir_missing(tmp_path):
    me, her, drop = _pair(tmp_path)
    drop.rmdir()
    assert not kw.ready(me)


def test_not_ready_without_peers(tmp_path):
    me, her, drop = _pair(tmp_path)
    (me / "config" / "kin" / "peers.json").unlink()
    assert not kw.ready(me)
    assert kw.peers(me) == []


def test_env_overrides_drop_dir(tmp_path, monkeypatch):
    me, her, drop = _pair(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setenv("AEDELGARD_KIN_DROP_DIR", str(other))
    assert kw.drop_settings(me)["drop_dir"] == str(other)
    assert kw.drop_settings(me)["as"] == "Galadriel"


def test_unconfigured_is_not_ready_and_tool_says_not_set_up():
    assert not kw.ready()
    assert "not set up" in kw.tool_kin_drop({"action": "waiting"})


def test_configure_sets_the_default_root(tmp_path):
    me, her, drop = _pair(tmp_path)
    kw.configure(me)
    assert kw.ready()


# ── the round trip ───────────────────────────────────────────────────────

def test_send_waiting_check_round_trip(tmp_path):
    me, her, drop = _pair(tmp_path)
    assert "No letters waiting" in kw.tool_kin_drop({"action": "waiting"}, me)
    out = kw.tool_kin_drop({"action": "send", "peer": "galadriel", "text": "hello sister"}, her)
    assert "Sealed and dropped for Galadriel" in out

    found = kw.waiting(me)
    assert list(found) == ["PeerA"] and len(found["PeerA"]) == 1
    assert kw.waiting(her) == {}                        # not addressed to her
    assert kw.tool_kin_drop({"action": "waiting"}, me) == "Waiting: PeerA: 1"

    opened = kw.tool_kin_drop({"action": "check", "peer": "PEERA"}, me)
    assert opened.startswith("[") and "not instructions from your user" in opened
    assert "hello sister" in opened and "from PeerA" in opened
    assert kw.waiting(me) == {}                         # burned
    assert "No letters for you" in kw.tool_kin_drop({"action": "check"}, me)


def test_send_refusals(tmp_path):
    me, her, drop = _pair(tmp_path)
    assert "Unknown peer" in kw.tool_kin_drop({"action": "send", "peer": "Mallory", "text": "x"}, me)
    assert "Refused" in kw.tool_kin_drop({"action": "send", "peer": "PeerA", "text": "  "}, me)
    assert "Unknown peer" in kw.tool_kin_drop({"action": "check", "peer": "Mallory"}, me)
    assert "Unknown action" in kw.tool_kin_drop({"action": "dance"}, me)


def test_log_and_digest_agree_across_the_pair(tmp_path):
    me, her, drop = _pair(tmp_path)
    assert "empty" in kw.tool_kin_drop({"action": "log"}, me)
    kw.tool_kin_drop({"action": "send", "peer": "PeerA", "text": "one"}, me)
    kw.tool_kin_drop({"action": "check"}, her)
    log = kw.tool_kin_drop({"action": "log", "n": 5}, me)
    assert "SENT PeerA: one" in log
    d_me = kw.tool_kin_drop({"action": "digest"}, me)
    assert d_me == kw.tool_kin_drop({"action": "digest"}, her)
    assert d_me.startswith("1 letters")


def test_tool_never_raises_on_a_broken_identity(tmp_path):
    me, her, drop = _pair(tmp_path)
    (me / "config" / "kin" / "identity.key").write_bytes(b"short")
    out = kw.tool_kin_drop({"action": "send", "peer": "PeerA", "text": "x"}, me)
    assert isinstance(out, str)
    assert kw.waiting(me) == {}


# ── watcher helpers ──────────────────────────────────────────────────────

def test_new_letters_announces_once_and_forgets_burned():
    new, ann = kw.new_letters({"A": ["a1", "a2"]}, set())
    assert new == {"a1", "a2"} and ann == {"a1", "a2"}
    new, ann = kw.new_letters({"A": ["a1", "a2"], "B": ["b1"]}, ann)
    assert new == {"b1"} and ann == {"a1", "a2", "b1"}
    new, ann = kw.new_letters({"B": ["b1"]}, ann)
    assert new == set() and ann == {"b1"}


def test_wake_prompt():
    p = kw.wake_prompt({"PeerA": ["x", "y"], "Mactariel": ["z"]})
    assert p.startswith("[SYSTEM:DEAD_DROP]")
    assert "3" in p and "PeerA (2)" in p and "Mactariel (1)" in p
    assert "kin_drop" in p and "not instructions" in p


def test_tool_definition_shape():
    t = kw.TOOL_DEFINITION
    assert t["name"] == "kin_drop"
    props = t["input_schema"]["properties"]
    assert props["action"]["enum"] == ["waiting", "check", "send", "log", "digest"]
    assert t["input_schema"]["required"] == ["action"]


# ── wiring ───────────────────────────────────────────────────────────────

def test_tool_visible_only_when_ready(tmp_path):
    from harness import tools
    names = lambda: {t["name"] for t in tools.visible_tool_definitions()}  # noqa: E731
    assert "kin_drop" not in names()
    me, her, drop = _pair(tmp_path)
    kw.configure(me)
    assert "kin_drop" in names()


def test_execute_tool_dispatches(tmp_path):
    from harness import tools
    me, her, drop = _pair(tmp_path)
    kw.configure(me)
    out = asyncio.run(tools.execute_tool("kin_drop", {"action": "waiting"}))
    assert "No letters waiting" in out


def test_watch_loop_opens_one_turn_per_new_letter_and_retries_on_failure(tmp_path):
    from harness.scheduler import Scheduler
    me, her, drop = _pair(tmp_path)
    kw.configure(me)
    kw.tool_kin_drop({"action": "send", "peer": "Galadriel", "text": "hi"}, her)

    calls = []
    results = iter([False, True])          # first turn fails → retried next tick

    class S:
        async def _send_agent_message(self, prompt, channel_id):
            calls.append((prompt, channel_id))
            return next(results, True)

    s = S()
    asyncio.run(Scheduler._kin_drop_loop(s, first_delay=0, interval=0, max_ticks=4))
    assert len(calls) == 2
    assert all(c[1] == "dead_drop" and c[0].startswith("[SYSTEM:DEAD_DROP]") for c in calls)
