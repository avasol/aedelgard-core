"""THE BOOT-SAFE ENV & KIN PARITY SUITE (2026-10-19).

Eliminates the class of unguarded numeric environment-variable parses across
harness/, tower/, and discord_bot/ (so a malformed .env value like
AGENT_HTTP_READ_TIMEOUT=300s never stops the body from importing or booting),
allows the Discord extension's pure helpers to load without discord.py
installed, teaches scars.py to read legacy `| bearing:` entries alongside
`| corridor:`, ensures InboundRouter.on_message / on_command initialize conv
safely and notify on command failure, and exposes `kin_drop ... digest` as a
top-level CLI subcommand with optional peer filtering.
"""
from __future__ import annotations

import ast
import asyncio
import importlib
import json
import runpy
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _inside_value_error_try(tree: ast.AST, target: ast.AST) -> bool:
    """Return True if ``target`` sits inside the body of a ``try`` statement
    that catches ``ValueError``, ``Exception``, or a bare ``except:`` — or
    inside a helper function named ``_env_int`` / ``_env_float``."""
    parent_map: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parent_map[child] = node

    cur: ast.AST | None = target
    while cur is not None:
        parent = parent_map.get(cur)
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if parent.name in ("_env_int", "_env_float"):
                return True
        if isinstance(parent, ast.Try) and cur in parent.body:
            for handler in parent.handlers:
                if handler.type is None:
                    return True
                seg = ast.unparse(handler.type)
                if any(tok in seg for tok in ("ValueError", "Exception", "BaseException")):
                    return True
        cur = parent
    return False


def test_all_env_numeric_parses_are_guarded_ast():
    """Every int(...) or float(...) over os.environ / getenv in harness/,
    tower/, and discord_bot/ must be guarded against ValueError."""
    offenders: list[str] = []
    for folder in ("harness", "tower", "discord_bot"):
        base = ROOT / folder
        if not base.exists():
            continue
        for path in sorted(base.rglob("*.py")):
            src = path.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(path))
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Name)
                        and node.func.id in ("int", "float")):
                    continue
                seg = ast.get_source_segment(src, node) or ""
                if "environ" not in seg and "getenv" not in seg:
                    continue
                if not _inside_value_error_try(tree, node):
                    rel = path.relative_to(ROOT).as_posix()
                    offenders.append(f"{rel}:{node.lineno}: {seg}")
    assert offenders == [], (
        "Unguarded int/float over os.environ found (wrap in try/except "
        "ValueError or use _env_int/_env_float):\n  " + "\n  ".join(offenders)
    )


def test_malformed_env_vars_do_not_crash_module_imports_or_providers(monkeypatch):
    bad_vars = {
        "AGENT_HTTP_READ_TIMEOUT": "300s",
        "AGENT_HTTP_MAX_RETRIES": "once",
        "GEMINI_THINKING_BUDGET": "auto",
        "AGENT_FALLBACK_RETRY_PRIMARY_S": "1h",
        "PALACE_MINE_LOCK_WAIT_SEC": "150s",
        "PALACE_MINE_LOCK_POLL_SEC": "fast",
        "PALACE_UNMINED_SWEEP_SEC": "10m",
        "PALACE_UNMINED_MAX_FAILURES": "six",
        "PALACE_UNMINED_BACKOFF_CAP_SEC": "6h",
        "PALACE_MINE_MAX_FILES": "many",
        "PALACE_MINE_MAX_BYTES": "25mb",
        "AEDELGARD_ROLLOVER_IDLE_S": "5m",
        "AEDELGARD_ROLLOVER_MIN_TOKENS": "60k",
        "AEDELGARD_ROLLOVER_KEEP": "two",
        "AEDELGARD_AGENT_TURN_DEADLINE": "10m",
        "DISCORD_AUTHORIZED_USER_ID": "not-an-int",
        "DISCORD_CHANNEL_ID": "not-an-int",
        "APPROVAL_TIMEOUT_MINUTES": "forever",
    }
    for k, v in bad_vars.items():
        monkeypatch.setenv(k, v)

    from harness import palace_mine_guard, providers, rollover, scheduler

    prov_ns = runpy.run_path(str(ROOT / "harness" / "providers.py"))
    importlib.reload(palace_mine_guard)
    importlib.reload(rollover)
    importlib.reload(scheduler)

    assert prov_ns["_DEFAULT_READ_TIMEOUT"] == 600.0
    assert prov_ns["_DEFAULT_MAX_RETRIES"] == 1
    t = providers._client_timeout()
    assert t.read == 600.0

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    gem = providers.GeminiProvider()
    assert gem.thinking_budget == 0


def test_discord_extension_main_loads_without_discord_installed(monkeypatch):
    monkeypatch.setitem(sys.modules, "discord", None)
    server_main = ROOT / "extensions_builtin" / "aedelgard-discord" / "server" / "main.py"
    mod = runpy.run_path(str(server_main))
    parse = mod["parse_conv"]
    assert parse("dm:42") == ("dm", 42)
    assert parse("555") == ("channel", 555)


def test_optional_dep_tests_use_importorskip():
    for rel in (
        "tests/test_chroma_refresh.py",
        "tests/test_noise_purge_migration.py",
        "tests/test_discord_commands.py",
        "tests/test_discord_extension.py",
    ):
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert "pytest.importorskip(" in src, f"{rel} must use pytest.importorskip"


def test_inbound_router_initializes_conv_and_notifies_on_command_failure(tmp_path):
    from harness.channel_owners import InboundRouter, Owners

    store = Owners(tmp_path)
    store.bind("aedelgard-discord", "100000000000000001", conv="999", name="Owner")
    sent: list[tuple[str, str]] = []

    async def fake_respond(content, channel_id):
        return "ok"

    async def failing_command(name, conv, channel_id, args=""):
        raise RuntimeError("boom")

    async def fake_send(conv, text, attachments=None):
        sent.append((conv, text))

    router = InboundRouter(
        "aedelgard-discord",
        store,
        respond=fake_respond,
        send=fake_send,
        command=failing_command,
    )

    class BrokenDict(dict):
        def get(self, key, default=None):
            raise RuntimeError("broken dict")

    # Must not raise UnboundLocalError when conv is never assigned before exception
    asyncio.run(router.on_message(BrokenDict()))
    asyncio.run(router.on_command(BrokenDict()))

    # Failing command from owner must notify the user so deferred interactions close
    asyncio.run(router.on_command({
        "conv": "999",
        "sender": "100000000000000001",
        "name": "status",
    }))
    assert len(sent) == 1
    assert sent[0][0] == "999"
    assert "failed" in sent[0][1].lower()


def test_scars_list_accepts_legacy_bearing_and_corridor_labels(tmp_path, monkeypatch):
    from harness import scars

    scars_file = tmp_path / "SCARS.md"
    scars_file.write_text(
        "# SCARS\n\n<!-- scars:begin -->\n"
        "- [S001 | promoted 2026-09-20 | bearing: aedelgard] Legacy bearing scar.\n"
        "- [S002 | promoted 2026-09-25 | corridor: aedelgard] Modern corridor scar.\n"
        "<!-- scars:end -->\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AEDELGARD_SCARS_FILE", str(scars_file))
    monkeypatch.setenv("AEDELGARD_MEMORY_DIR", str(tmp_path / "memory"))

    parsed = scars.list_scars()
    assert [s["id"] for s in parsed] == ["S001", "S002"]
    assert parsed[0]["corridor"] == "aedelgard"
    assert parsed[1]["corridor"] == "aedelgard"

    out = scars.promote("Third scar.")
    assert out.startswith("Promoted S003 (3/12).")
    assert [s["id"] for s in scars.list_scars()] == ["S001", "S002", "S003"]


def test_kin_drop_cli_supports_top_level_digest_subcommand_and_peer_filter(tmp_path, capsys):
    pytest.importorskip("cryptography")
    from harness import kin_drop, kinlink

    kin_a = tmp_path / "kin_a"
    kin_b = tmp_path / "kin_b"
    _, pub_a = kinlink.load_or_create_identity(kin_a)
    _, pub_b = kinlink.load_or_create_identity(kin_b)
    kinlink.trust_peer(kin_a, "PeerB", kinlink.b64u(pub_b), imprinted_by="test")
    fp_a = kinlink.pub_fp(pub_a)
    fp_b = kinlink.pub_fp(pub_b)

    lines = [
        json.dumps({"at": "2026-10-19T00:00:00+00:00", "event": "sent", "id": "abc123", "from_fp": fp_a, "to_fp": fp_b, "body": "hi"}),
        json.dumps({"at": "2026-10-19T00:01:00+00:00", "event": "sent", "id": "other99", "from_fp": "oldfp000", "to_fp": fp_b, "body": "old"}),
    ]
    (kin_a / "drop_witness.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    rc1 = kin_drop._main(["--kin-dir", str(kin_a), "log", "--digest"])
    out1 = capsys.readouterr().out.strip()
    rc2 = kin_drop._main(["--kin-dir", str(kin_a), "digest"])
    out2 = capsys.readouterr().out.strip()
    rc3 = kin_drop._main(["--kin-dir", str(kin_a), "digest", "--peer", "peerb"])
    out3 = capsys.readouterr().out.strip()

    assert rc1 == 0 and rc2 == 0 and rc3 == 0
    assert out1 == out2
    assert out1.startswith("2 letters  ")
    assert out3.startswith("1 letters  ")
