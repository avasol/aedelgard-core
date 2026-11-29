"""SPEC_channels.md §8 / §8.1 (C3b): the Discord token moves into the ring, the owner
id becomes a binding once, history keeps its old keys, and a channel token can only
come from the ring. Written first (planner)."""
import asyncio
import json
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from harness import capabilities
from harness import channel_migration as cm
from harness import keyring as kr
from harness import local_keyring as lk
from harness.channel_owners import InboundRouter, Owners

ROOT = Path(__file__).resolve().parent.parent
EXT = "aedelgard-discord"


def _env(tmp_path, text):
    p = tmp_path / ".env"
    p.write_text(text, encoding="utf-8")
    return p


# ── token: file → ring ───────────────────────────────────────────────────

def test_env_file_token_reads_the_file_never_the_process(tmp_path, monkeypatch):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "from-process")
    p = _env(tmp_path, "TOWER_PORT=8080\n")
    assert cm.env_file_token(p) is None
    p = _env(tmp_path, "TOWER_PORT=8080\nDISCORD_BOT_TOKEN=from-file\n")
    assert cm.env_file_token(p) == "from-file"
    assert cm.env_file_token(tmp_path / "missing.env") is None


def test_strip_env_token_keeps_every_other_line(tmp_path):
    p = _env(tmp_path, "# head\nA=1\nDISCORD_BOT_TOKEN=x\nB=2\nDISCORD_BOT_TOKEN=y\nC=3\n")
    assert cm.strip_env_token(p) is True
    assert p.read_text(encoding="utf-8").splitlines() == ["# head", "A=1", "B=2", "C=3"]
    assert cm.strip_env_token(p) is False
    assert cm.strip_env_token(tmp_path / "missing.env") is False


def test_move_token_fills_an_empty_slot_only(tmp_path):
    p = _env(tmp_path, "DISCORD_BOT_TOKEN=tok\n")
    ring = {"anthropic": {"key": "sk"}}
    assert cm.move_token(p, ring) is True
    assert ring["discord"]["key"] == "tok" and ring["anthropic"] == {"key": "sk"}
    ring2 = {"discord": {"key": "older"}}
    assert cm.move_token(p, ring2) is False and ring2["discord"]["key"] == "older"
    assert cm.move_token(_env(tmp_path, "A=1\n"), {}) is False


def test_migrate_token_local_ring_saves_then_strips(tmp_path):
    p = _env(tmp_path, "TOWER_PORT=8080\nDISCORD_BOT_TOKEN=tok\n")
    lk.save(p, {"anthropic": {"key": "sk"}, "_active": "anthropic"})
    assert cm.migrate_token(p) == "moved"
    ring = lk.load(p)
    assert ring["discord"]["key"] == "tok" and ring["anthropic"]["key"] == "sk"
    assert "DISCORD_BOT_TOKEN" not in p.read_text(encoding="utf-8")
    assert "TOWER_PORT=8080" in p.read_text(encoding="utf-8")
    assert cm.migrate_token(p) == "none"


def test_migrate_token_keeps_existing_ring_token_and_strips_file(tmp_path):
    p = _env(tmp_path, "DISCORD_BOT_TOKEN=newer-in-file\n")
    lk.save(p, {"discord": {"key": "ring-tok"}})
    assert cm.migrate_token(p) == "kept"
    assert lk.load(p)["discord"]["key"] == "ring-tok"
    assert "DISCORD_BOT_TOKEN" not in p.read_text(encoding="utf-8")


def test_migrate_token_cloud_ring(tmp_path):
    aedk = "aedk_test_" + "x" * 40
    p = _env(tmp_path, "DISCORD_BOT_TOKEN=tok\n")
    kr.save(p, aedk, {"openai": {"key": "sk-o"}})
    assert cm.migrate_token(p, aedk) == "moved"
    assert kr.load(p, aedk)["discord"]["key"] == "tok"
    assert "DISCORD_BOT_TOKEN" not in p.read_text(encoding="utf-8")


def test_migrate_token_without_a_ring_leaves_the_file(tmp_path):
    p = _env(tmp_path, "DISCORD_BOT_TOKEN=tok\n")
    assert cm.migrate_token(p) == "no_ring"
    assert "DISCORD_BOT_TOKEN=tok" in p.read_text(encoding="utf-8")
    assert not (tmp_path / lk.RING_NAME).exists()


def test_migrate_token_never_raises(tmp_path):
    p = _env(tmp_path, "DISCORD_BOT_TOKEN=tok\n")
    (tmp_path / lk.RING_NAME).write_bytes(b"garbage")
    assert cm.migrate_token(p) in ("moved", "kept", "none", "no_ring", "error")
    assert "DISCORD_BOT_TOKEN=tok" in p.read_text(encoding="utf-8")


def test_pop_inherited_removes_channel_tokens_only():
    env = {"DISCORD_BOT_TOKEN": "a", "AEDELGARD_KEY_DISCORD": "b",
           "AEDELGARD_KEY_ELEVENLABS": "c", "PATH": "/bin"}
    cm.pop_inherited(env)
    assert env == {"AEDELGARD_KEY_ELEVENLABS": "c", "PATH": "/bin"}


# ── owner: the one exception to pairing ──────────────────────────────────

def test_migrate_owner_binds_once_with_dm_default(tmp_path):
    p = _env(tmp_path, "DISCORD_AUTHORIZED_USER_ID=111222333444555666\n")
    assert cm.migrate_owner(tmp_path, p, {}) is True
    o = Owners(tmp_path)
    assert o.is_owner(EXT, "111222333444555666")
    assert o.default_place() == {"ext": EXT, "conv": "dm:111222333444555666"}
    assert json.loads((tmp_path / "channels" / "migrated.json").read_text())[EXT]
    o.unbind(EXT, "111222333444555666")
    assert cm.migrate_owner(tmp_path, p, {}) is False
    assert not Owners(tmp_path).is_owner(EXT, "111222333444555666")


def test_migrate_owner_reads_environ_when_file_lacks_it(tmp_path):
    p = _env(tmp_path, "A=1\n")
    assert cm.migrate_owner(tmp_path, p, {"DISCORD_AUTHORIZED_USER_ID": "42"}) is True
    assert Owners(tmp_path).is_owner(EXT, "42")


@pytest.mark.parametrize("bad", ["", "0x12", "abc", "12 34"])
def test_migrate_owner_ignores_non_digit_ids(tmp_path, bad):
    p = _env(tmp_path, f"DISCORD_AUTHORIZED_USER_ID={bad}\n")
    assert cm.migrate_owner(tmp_path, p, {}) is False
    assert Owners(tmp_path).bound(EXT) == []


def test_migrate_owner_leaves_existing_binding_and_place(tmp_path):
    o = Owners(tmp_path)
    o.bind(EXT, "7", conv="555")
    o.set_default_place("aedelgard-telegram", "9")
    p = _env(tmp_path, "DISCORD_AUTHORIZED_USER_ID=42\n")
    assert cm.migrate_owner(tmp_path, p, {}) is False
    o2 = Owners(tmp_path)
    assert o2.is_owner(EXT, "7") and not o2.is_owner(EXT, "42")
    assert o2.default_place() == {"ext": "aedelgard-telegram", "conv": "9"}


def test_migrate_owner_never_raises(tmp_path):
    p = _env(tmp_path, "DISCORD_AUTHORIZED_USER_ID=42\n")
    (tmp_path / "channels").mkdir()
    (tmp_path / "channels" / "migrated.json").write_text("{not json")
    cm.migrate_owner(tmp_path, p, {})  # must not raise


# ── history keeps its keys ───────────────────────────────────────────────

def test_journal_key():
    assert cm.journal_key(EXT, "123") == "123"
    assert cm.journal_key("aedelgard-telegram", "5") == "aedelgard-telegram:5"


def test_router_uses_bare_ids_for_discord(tmp_path):
    o = Owners(tmp_path)
    o.bind(EXT, "42")
    seen = []

    async def respond(content, key):
        seen.append(key)
        return "ok"

    async def send(conv, text):
        pass

    r = InboundRouter(EXT, o, respond, send)
    asyncio.run(r.on_message({"conv": "999", "sender": "42", "text": "hi"}))
    assert seen == ["999"]
    o.bind("aedelgard-telegram", "42")
    r2 = InboundRouter("aedelgard-telegram", o, respond, send)
    asyncio.run(r2.on_message({"conv": "5", "sender": "42", "text": "hi"}))
    assert seen[-1] == "aedelgard-telegram:5"


# ── a channel token only from the ring ───────────────────────────────────

def test_capabilities_channel_slot_needs_channel_kind():
    env = {"AEDELGARD_KEY_DISCORD": "t"}
    assert capabilities.secret("discord", env) is None
    assert capabilities.secret("discord", env, kind="mcp") is None
    assert capabilities.secret("discord", env, kind="channel") == "t"
    assert capabilities.secret("anthropic", {"AEDELGARD_KEY_ANTHROPIC": "x"},
                               kind="channel") is None
    assert "discord" in capabilities.present(env)


def test_ring_env_exports_discord_as_capability_not_legacy_name():
    out = capabilities.ring_env({"discord": {"key": "t"}, "anthropic": {"key": "sk"}})
    assert out.get("AEDELGARD_KEY_DISCORD") == "t"
    assert "AEDELGARD_KEY_ANTHROPIC" not in out


def test_keyring_never_writes_discord_bot_token():
    env = {}
    kr.hydrate_process_env({"discord": {"key": "t"}}, env)
    assert "DISCORD_BOT_TOKEN" not in env
    assert env.get("AEDELGARD_KEY_DISCORD") == "t"
    lines = kr.brain_env_lines({"discord": {"key": "t"}}, "aedk_x", "https://b")
    assert not any(l.startswith("DISCORD_BOT_TOKEN") for l in lines)
    assert not any("=t" == l[-2:] and "DISCORD" in l for l in lines)


def test_channel_load_grants_the_discord_key(tmp_path, monkeypatch):
    from harness import extensions as ex
    from harness import ext_runtime
    monkeypatch.setenv("AEDELGARD_KEY_DISCORD", "tok-ring")
    import shutil
    dest = tmp_path / "extensions" / EXT
    shutil.copytree(ROOT / "extensions_builtin" / EXT, dest)
    ex.approve(tmp_path, EXT)
    rt = ext_runtime.Runtime.load(tmp_path)
    assert EXT in rt.loaded, (rt.errors, rt.dormant)
    assert rt.channel_specs[EXT]["env"]["AEDELGARD_KEY_DISCORD"] == "tok-ring"
    monkeypatch.delenv("AEDELGARD_KEY_DISCORD")
    rt2 = ext_runtime.Runtime.load(tmp_path)
    assert rt2.dormant.get(EXT) == ["discord"]


# ── main.py wiring (static: main() starts a whole body) ──────────────────

def test_main_reads_no_legacy_token_and_migrates_first():
    src = (ROOT / "main.py").read_text(encoding="utf-8")
    assert 'os.environ.get("DISCORD_BOT_TOKEN")' not in src
    assert "channel_migration" in src
    i_mig = src.index("migrate_token")
    i_pop = src.index("pop_inherited")
    i_hyd = src.index("hydrate_startup")
    assert i_mig < i_pop < i_hyd
    assert "migrate_owner" in src
    assert "mcp_host" in src and "supported()" in src


# ── the Discord server resolves dm:<id> ──────────────────────────────────

def test_discord_server_parse_conv():
    import runpy
    mod = runpy.run_path(str(ROOT / "extensions_builtin" / EXT / "server" / "main.py"))
    parse = mod["parse_conv"]
    assert parse("dm:42") == ("dm", 42)
    assert parse("555") == ("channel", 555)
    for bad in ("dm:", "dm:x", "abc", ""):
        with pytest.raises(ValueError):
            parse(bad)


# ── /model wording ───────────────────────────────────────────────────────

def test_model_wording_never_points_at_a_slash_keys():
    from harness import commands
    ctx = MagicMock()
    ctx.held_providers.return_value = []
    ctx.catalogue.return_value = [{"provider": "anthropic", "id": "m1", "status": "active"}]
    ctx.current_model.return_value = None
    for args in ("", "anthropic", "anthropic m1"):
        out = commands.run("model", args, ctx)
        assert "/keys" not in json.dumps(out)
        if args == "":   # SPEC_guides §3.3: no key yet → the Add a model… choice
            assert [o["value"] for o in out["options"]] == ["model add"]
        else:
            assert "Keys" in out.get("text", "")
    out = commands.run("model", "nebius", ctx)
    assert out["text"] == "No model or provider named nebius is available on this body."


# ── review finding: os.environ is not a dict ─────────────────────────────

def test_pop_inherited_works_on_the_real_process_environment(monkeypatch):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "a")
    monkeypatch.setenv("AEDELGARD_KEY_DISCORD", "b")
    cm.pop_inherited(os.environ)
    assert "DISCORD_BOT_TOKEN" not in os.environ
    assert "AEDELGARD_KEY_DISCORD" not in os.environ


def test_migrate_owner_reads_the_real_process_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("DISCORD_AUTHORIZED_USER_ID", "77")
    p = _env(tmp_path, "A=1\n")
    assert cm.migrate_owner(tmp_path, p, os.environ) is True
    assert Owners(tmp_path).is_owner(EXT, "77")
