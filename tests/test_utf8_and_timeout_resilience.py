"""Tests for UTF-8 decode resilience, channel error reporting, and Gemini read timeout.

Covers the three systemic harness fixes:
1. MemoryManager._read_file resilience against non-UTF-8 (e.g. Windows cp1252 byte 0x97 em-dash)
   in config/*.md, logging file path and byte offset instead of bricking every turn.
2. InboundRouter.on_message / on_command logging type(exc).__name__ + repr(exc) (since
   str(httpx.ReadTimeout) is empty "") and notifying the user when a turn fails/times out
   instead of failing silently.
3. GeminiProvider using _client_timeout() (300s default, configurable via AGENT_HTTP_READ_TIMEOUT
   or GEMINI_HTTP_READ_TIMEOUT) instead of a hardcoded 120.0s read timeout.
"""
import asyncio
import logging
from pathlib import Path

import httpx
import pytest

from harness.channel_owners import InboundRouter, Owners
from harness.memory import MemoryManager
from harness.providers import GeminiProvider


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# ── 1. memory._read_file UTF-8 resilience ──────────────────────────────────

def test_memory_read_file_handles_cp1252_byte_0x97_and_logs_offset(tmp_path, caplog):
    """A config/*.md file containing a Windows-1252 em-dash (byte 0x97) must not
    raise UnicodeDecodeError during build_stable_text() / build_system_blocks().
    It must log a warning naming the file path and byte offset, and still load
    the text (using replacement or cp1252 fallback)."""
    config_dir = tmp_path / "config"
    memory_dir = tmp_path / "memory"
    config_dir.mkdir()
    memory_dir.mkdir()

    (config_dir / "SOUL.md").write_text("# Soul\nI am Claudia.", encoding="utf-8")
    # Write a CONTEXT.md with byte 0x97 (cp1252 em-dash) at a known offset
    prefix = b"# Context\nRepo exists now, so the moratorium is lifted "
    bad_bytes = prefix + b"\x97" + b" start with docs.\n"
    context_file = config_dir / "CONTEXT.md"
    context_file.write_bytes(bad_bytes)

    mm = MemoryManager(config_dir=config_dir, memory_dir=memory_dir)
    with caplog.at_level(logging.WARNING):
        stable = mm.build_stable_text()
        blocks = mm.build_system_blocks()

    assert "Repo exists now, so the moratorium is lifted" in stable
    assert "start with docs." in stable
    assert any("CONTEXT.md" in rec.message and str(len(prefix)) in rec.message
               for rec in caplog.records), (
        f"Expected warning with CONTEXT.md and byte offset {len(prefix)}, "
        f"got {[r.message for r in caplog.records]}"
    )
    assert blocks and blocks[0]["text"]


# ── 2. channel_owners.py exception logging + user notice on timeout/error ──

def test_inbound_router_logs_exception_repr_and_notifies_user_on_timeout(tmp_path, caplog):
    """When respond() raises an exception whose str(exc) is empty (like
    httpx.ReadTimeout('')), InboundRouter.on_message must:
    1. Log type(exc).__name__ and repr(exc) so the log line is never blank.
    2. Send a short notice to the user on the conversation ('timed out' / 'try again')
       instead of dropping into silence.
    """
    sent = []

    async def failing_respond(content, channel_id):
        raise httpx.ReadTimeout("")

    async def record_send(conv, text, attachments=None):
        sent.append((conv, text))

    owners = Owners(tmp_path)
    owners.bind("dc", "user-1")
    router = InboundRouter("dc", owners, respond=failing_respond, send=record_send)

    with caplog.at_level(logging.WARNING):
        run(router.on_message({"conv": "chan-1", "sender": "user-1", "text": "hello"}))

    # 1. Log includes ReadTimeout and repr
    matching_logs = [r.message for r in caplog.records
                     if "Channel inbound message failed" in r.message]
    assert matching_logs, "Expected 'Channel inbound message failed' warning"
    assert "ReadTimeout" in matching_logs[0], (
        f"Expected exception type/repr in log, got: {matching_logs[0]!r}"
    )

    # 2. User receives a short timeout notice instead of silence
    assert len(sent) == 1, f"Expected 1 error notice sent to user, got {sent}"
    conv, msg = sent[0]
    assert conv == "chan-1"
    assert "timed out" in msg.lower() or "try again" in msg.lower()


def test_inbound_router_on_command_logs_exception_type_and_repr(tmp_path, caplog):
    """InboundRouter.on_command must also log type(exc).__name__ / repr(exc) when a
    command handler raises an exception with an empty message."""
    async def failing_cmd(name, conv, channel_id, args=""):
        raise httpx.ReadTimeout("")

    async def noop_respond(content, channel_id):
        return "ok"

    sent = []

    async def record_send(conv, text, attachments=None):
        sent.append((conv, text))

    owners = Owners(tmp_path)
    owners.bind("dc", "user-1")
    router = InboundRouter("dc", owners, respond=noop_respond, send=record_send,
                           command=failing_cmd)

    with caplog.at_level(logging.WARNING):
        run(router.on_command({"conv": "chan-1", "sender": "user-1", "name": "status"}))

    matching_logs = [r.message for r in caplog.records
                     if "Channel inbound command failed" in r.message]
    assert matching_logs, "Expected 'Channel inbound command failed' warning"
    assert "ReadTimeout" in matching_logs[0]


# ── 3. GeminiProvider read timeout ─────────────────────────────────────────

def test_gemini_provider_uses_configured_read_timeout(monkeypatch):
    """GeminiProvider must not hardcode a 120s read timeout; it must default to at
    least _DEFAULT_READ_TIMEOUT (300s) and respect AGENT_HTTP_READ_TIMEOUT."""
    monkeypatch.setenv("GEMINI_API_KEY", "test-gem-key")
    monkeypatch.delenv("AGENT_HTTP_READ_TIMEOUT", raising=False)
    monkeypatch.delenv("GEMINI_HTTP_READ_TIMEOUT", raising=False)

    prov_default = GeminiProvider(api_key="test-gem-key")
    assert prov_default._client.timeout.read >= 300.0, (
        f"Expected Gemini read timeout >= 300.0s, got {prov_default._client.timeout.read}"
    )

    monkeypatch.setenv("AGENT_HTTP_READ_TIMEOUT", "420")
    prov_custom = GeminiProvider(api_key="test-gem-key")
    assert prov_custom._client.timeout.read == 420.0
