"""THE HERALD AT THE GATE (2026-10-13) — acceptance.

The body announces its own wake over paired channels: one templated line,
zero brain tokens, once per process life, suppressed when a one-shot wake is
armed, silent (not crashed) when no channel exists. See SPEC_boot_herald.md.
"""
from __future__ import annotations

import asyncio

import pytest

from harness import boot_herald


class FakeHub:
    def __init__(self, deliver_to=None, fail=False):
        self.deliveries = []
        self._targets = deliver_to if deliver_to is not None else ["discord"]
        self._fail = fail

    async def deliver(self, message, event=None, presented=True):
        if self._fail:
            raise RuntimeError("boom")
        if self._targets:
            self.deliveries.append((message, event))
        return list(self._targets)


def _announce(hub, **kw):
    kw.setdefault("name", "Aedelgard")
    kw.setdefault("version", "1.27.87-mind")
    kw.setdefault("brain", "claude-fable-5")
    kw.setdefault("pending_wake", None)
    kw.setdefault("retries", 3)
    kw.setdefault("delay", 0)
    return asyncio.run(boot_herald.announce(hub, **kw))


# ── compose ──────────────────────────────────────────────────────────────────

def test_compose_default_names_the_facts():
    text = boot_herald.compose_herald("Aedelgard", "1.27.87-mind", "claude-fable-5")
    assert "Aedelgard" in text
    assert "1.27.87-mind" in text
    assert "claude-fable-5" in text
    assert "\n" not in text.strip(), "the herald is one line"


def test_compose_honours_a_custom_template():
    text = boot_herald.compose_herald(
        "Galadriel", "1.27.87-mind", "claude-fable-5",
        template="Mae govannen — {name} woke on Mind {version}.")
    assert text == "Mae govannen — Galadriel woke on Mind 1.27.87-mind."


def test_compose_survives_unknown_placeholders():
    text = boot_herald.compose_herald(
        "A", "v", "b", template="{name} {nonsense} {version}")
    assert "A" in text and "v" in text  # no KeyError, boot never crashes


# ── announce ─────────────────────────────────────────────────────────────────

def test_announce_delivers_exactly_once_per_process():
    boot_herald.reset_for_tests()
    hub = FakeHub()
    assert _announce(hub) is True
    assert len(hub.deliveries) == 1
    # Second call in the same process life: silent no-op.
    assert _announce(hub) is False
    assert len(hub.deliveries) == 1


def test_announce_suppressed_when_wake_is_armed():
    boot_herald.reset_for_tests()
    hub = FakeHub()
    assert _announce(hub, pending_wake="[SYSTEM:WAKE:X] resume") is False
    assert hub.deliveries == []


def test_announce_retries_then_gives_up_silently_without_channels():
    boot_herald.reset_for_tests()
    hub = FakeHub(deliver_to=[])
    assert _announce(hub) is False
    # Nothing delivered → not marked announced → a later boot-path retry may
    # still succeed.
    hub2 = FakeHub()
    assert _announce(hub2) is True


def test_announce_disabled_by_off_template():
    boot_herald.reset_for_tests()
    hub = FakeHub()
    assert _announce(hub, template="off") is False
    assert hub.deliveries == []


def test_announce_never_raises_into_the_boot_path():
    boot_herald.reset_for_tests()
    hub = FakeHub(fail=True)
    assert _announce(hub) is False  # swallowed, logged, boot lives


# ── start_in_background (the boot wiring seam) ───────────────────────────────
#
# boot.py (build_agent) calls boot_herald.start_in_background(agent, scheduler, config_dir)
# once, after extensions/channels are loaded. The function derives the herald's
# facts the same way the rest of the body does, spawns a daemon thread running
# announce, and NEVER raises. Acceptance below monkeypatches announce to
# capture the derivation.

def _run_start(monkeypatch, tmp_path, agent, scheduler, version_text=None):
    captured = {}

    async def fake_announce(hub, **kw):
        captured.update(kw, hub=hub)
        return True

    monkeypatch.setattr(boot_herald, "announce", fake_announce)
    config_dir = tmp_path / "config"
    config_dir.mkdir(exist_ok=True)
    if version_text is not None:
        mind = tmp_path / "mind"
        mind.mkdir(exist_ok=True)
        (mind / ".version").write_text(version_text, encoding="utf-8")
    t = boot_herald.start_in_background(agent, scheduler, str(config_dir))
    if t is not None:
        t.join(timeout=5)
    return captured


class _Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def test_start_in_background_derives_the_facts(monkeypatch, tmp_path):
    hub = FakeHub()
    agent = _Obj(mind_name="Galadriel", model="claude-fable-5", channels=hub)
    scheduler = _Obj(pending_wake="[SYSTEM:WAKE:X]")
    got = _run_start(monkeypatch, tmp_path, agent, scheduler,
                     version_text="1.27.88-mind\n")
    assert got["name"] == "Galadriel"
    assert got["version"] == "1.27.88-mind"
    assert got["brain"] == "claude-fable-5"
    assert got["pending_wake"] == "[SYSTEM:WAKE:X]"
    assert got["hub"] is hub


def test_start_in_background_falls_back_gracefully(monkeypatch, tmp_path):
    hub = FakeHub()
    agent = _Obj(channels=hub)          # no mind_name, no model
    got = _run_start(monkeypatch, tmp_path, agent, None,  # no scheduler
                     version_text=None)                   # no mind/.version
    assert got["name"] == "Aedelgard"
    assert got["version"] == "dev"
    assert got["pending_wake"] is None


def test_start_in_background_without_hub_is_a_silent_noop(monkeypatch, tmp_path):
    agent = _Obj()  # no channels at all
    got = _run_start(monkeypatch, tmp_path, agent, None)
    assert got == {}  # never scheduled, never raised


def test_start_in_background_never_raises(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise RuntimeError("derivation exploded")

    monkeypatch.setattr(boot_herald, "announce", boom)
    agent = _Obj(channels=FakeHub())
    # Must swallow anything — a failed herald never touches the boot.
    boot_herald.start_in_background(agent, None, str(tmp_path))


# ── the real hub: journal once, never spam (field wound 2026-10-13) ──────────
# A channel-less Windows body showed one herald per retry in the chat thread:
# ChannelHub.deliver files to the tower journal on EVERY call, and announce()
# retries 24 times. The herald must reach the journal EXACTLY ONCE per process
# life, no matter how many channel retries run.

class FakeJournal:
    def __init__(self):
        self.entries = []

    def append(self, role, content, channel="default", meta=None):
        self.entries.append((role, content, channel))


class SlowChannel:
    """A channel that is down for the first N connected() checks."""
    name = "discord"

    def __init__(self, up_after=0):
        self._checks = 0
        self._up_after = up_after
        self.sent = []

    def connected(self):
        self._checks += 1
        return self._checks > self._up_after

    async def deliver(self, text):
        self.sent.append(text)
        return True


def _real_hub(journal, channels=()):
    from harness.channels import ChannelHub
    hub = ChannelHub(journal_getter=lambda: journal)
    for c in channels:
        hub.register(c)
    return hub


def test_channel_less_body_journals_the_herald_exactly_once():
    boot_herald.reset_for_tests()
    journal = FakeJournal()
    hub = _real_hub(journal)  # no channels at all — the Windows field case
    _announce(hub, retries=5)
    heralds = [e for e in journal.entries if "is awake" in str(e[1])]
    assert len(heralds) == 1, (
        f"the herald reached the journal {len(heralds)} times — it must "
        "appear exactly once per process life, retries or not")


def test_slow_channel_gets_one_line_and_journal_still_has_one_copy():
    boot_herald.reset_for_tests()
    journal = FakeJournal()
    ch = SlowChannel(up_after=2)  # Discord connects on the 3rd retry
    hub = _real_hub(journal, channels=[ch])
    assert _announce(hub, retries=5) is True
    heralds = [e for e in journal.entries if "is awake" in str(e[1])]
    assert len(heralds) == 1, "retries must not re-journal the herald"
    assert len(ch.sent) == 1, "the channel line is spoken once"
