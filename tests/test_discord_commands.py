"""THE COMMON TONGUE, CT2b-discord: the built-in Discord bot renders the core
command registry instead of its own hardcoded slash commands.

Pure tests: no network, no token. A bare commands.Bot is built but never run.
"""
from __future__ import annotations

import asyncio

import pytest

discord = pytest.importorskip("discord")
from discord.ext import commands as dcommands

from harness import commands
from discord_bot import bot as dbot


def _bare_bot():
    return dcommands.Bot(command_prefix="!", intents=discord.Intents.none())


async def _noop_runner(interaction, name, args):
    return None


# ── registration ───────────────────────────────────────────────────────────


def test_registers_every_registry_command():
    b = _bare_bot()
    names = dbot.register_registry_commands(b.tree, _noop_runner)
    want = [c.name for c in commands.registry()]
    assert list(names) == want
    assert sorted(c.name for c in b.tree.get_commands()) == sorted(want)


def test_descriptions_come_from_the_registry():
    b = _bare_bot()
    dbot.register_registry_commands(b.tree, _noop_runner)
    for c in commands.registry():
        assert b.tree.get_command(c.name).description == c.description


def test_arg_kinds_map_to_an_optional_text_option():
    b = _bare_bot()
    dbot.register_registry_commands(b.tree, _noop_runner)
    for c in commands.registry():
        params = b.tree.get_command(c.name).parameters
        if c.arg == "none":
            assert params == [], c.name
        else:
            assert [p.name for p in params] == ["text"], c.name
            assert params[0].required is False, c.name
            assert params[0].type == discord.AppCommandOptionType.string, c.name


def test_registration_follows_a_changed_registry(monkeypatch):
    extra = commands.Command("ping", "Answer pong.", "none", lambda ctx, a: {"kind": "text", "text": "pong"})
    monkeypatch.setattr(commands, "registry", lambda: [extra])
    b = _bare_bot()
    assert list(dbot.register_registry_commands(b.tree, _noop_runner)) == ["ping"]
    assert [c.name for c in b.tree.get_commands()] == ["ping"]


def test_create_bot_has_no_hardcoded_duplicates():
    """The old hand-written slash /new /status /compact are gone: the tree holds
    exactly the registry (registering both would raise CommandAlreadyRegistered)."""
    src = open(dbot.__file__, encoding="utf-8").read()
    assert "@bot.tree.command" not in src


# ── choices ────────────────────────────────────────────────────────────────


def test_split_choice_value():
    assert dbot.split_choice_value("model anthropic claude-x") == ("model", "anthropic claude-x")
    assert dbot.split_choice_value("status") == ("status", "")
    assert dbot.split_choice_value("  model   berget  ") == ("model", "berget")
    assert dbot.split_choice_value("") == ("", "")


def test_choice_select_options_caps_and_maps():
    opts = [{"label": f"L{i}", "value": f"model p m{i}", "hint": f"h{i}"} for i in range(40)]
    out = dbot.choice_select_options(opts)
    assert len(out) == 25
    assert all(isinstance(o, discord.SelectOption) for o in out)
    assert out[0].label == "L0" and out[0].value == "model p m0" and out[0].description == "h0"


def test_choice_select_options_trims_to_discord_limits():
    long = "x" * 300
    out = dbot.choice_select_options([{"label": long, "value": "model a b", "hint": long}])
    assert len(out[0].label) <= 100
    assert len(out[0].description) <= 100
    assert out[0].value == "model a b"


def test_choice_select_options_skips_bad_rows():
    out = dbot.choice_select_options([{"label": "ok", "value": "status"}, {"label": "no value"}, "junk", {"value": "  "}])
    assert [o.value for o in out] == ["status"]
    assert out[0].description is None


def test_choice_select_options_never_sends_overlong_value():
    out = dbot.choice_select_options([{"label": "a", "value": "v" * 101}])
    assert out == []


# ── running ────────────────────────────────────────────────────────────────


class _Ctx:
    def __init__(self, channel):
        self.channel = channel

    def status_text(self):
        return f"status of {self.channel}"


def test_run_registry_command_uses_the_conversation_ctx():
    seen = []

    def factory(cid):
        seen.append(cid)
        return _Ctx(cid)

    commands.set_context_factory(factory)
    try:
        res = asyncio.run(dbot.run_registry_command("status", "", "12345"))
    finally:
        commands.set_context_factory(None)
    assert seen == ["12345"]
    assert res == {"kind": "text", "text": "status of 12345"}


def test_run_registry_command_without_ctx_is_honest():
    commands.set_context_factory(None)
    res = asyncio.run(dbot.run_registry_command("status", "", "1"))
    assert res["kind"] == "text"
    assert "not available" in res["text"]


def test_run_registry_command_refuses_overlong_args():
    called = []
    commands.set_context_factory(lambda cid: called.append(cid) or _Ctx(cid))
    try:
        res = asyncio.run(dbot.run_registry_command("supreme", "a" * 4001, "1"))
    finally:
        commands.set_context_factory(None)
    assert called == []
    assert res["kind"] == "text" and "4,000" in res["text"]


# ── sync only on change ────────────────────────────────────────────────────


class _Tree:
    def __init__(self, fail=False):
        self.calls = 0
        self.fail = fail

    async def sync(self):
        self.calls += 1
        if self.fail:
            raise RuntimeError("rate limited")
        return []


def test_sync_first_time_writes_hash(tmp_path):
    p = tmp_path / "discord_command_hash.txt"
    t = _Tree()
    assert asyncio.run(dbot.sync_if_changed(t, p)) is True
    assert t.calls == 1
    assert p.read_text().strip() == commands.registry_hash(commands.registry())


def test_sync_skipped_when_hash_unchanged(tmp_path):
    p = tmp_path / "discord_command_hash.txt"
    p.write_text(commands.registry_hash(commands.registry()))
    t = _Tree()
    assert asyncio.run(dbot.sync_if_changed(t, p)) is False
    assert t.calls == 0


def test_sync_runs_when_hash_differs(tmp_path):
    p = tmp_path / "discord_command_hash.txt"
    p.write_text("stale")
    t = _Tree()
    assert asyncio.run(dbot.sync_if_changed(t, p)) is True
    assert t.calls == 1


def test_failed_sync_keeps_old_hash(tmp_path):
    p = tmp_path / "discord_command_hash.txt"
    p.write_text("stale")
    t = _Tree(fail=True)
    assert asyncio.run(dbot.sync_if_changed(t, p)) is False
    assert t.calls == 1
    assert p.read_text() == "stale"


# ── the stored hash belongs to one Discord application ─────────────────────


def test_hash_path_is_per_application(tmp_path):
    a = dbot.command_hash_path(tmp_path, 111)
    b = dbot.command_hash_path(tmp_path, 222)
    assert a != b
    assert a.parent == tmp_path and "111" in a.name


def test_on_ready_uses_the_per_application_path():
    """A new bot token (a different application) must sync even when the old
    application's hash is stored: Discord keeps commands per application."""
    src = open(dbot.__file__, encoding="utf-8").read()
    assert "command_hash_path(" in src
    assert '"discord_command_hash.txt"' not in src
