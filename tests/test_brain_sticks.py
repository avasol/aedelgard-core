"""THE BRAIN STICKS (2026-10-14) — a chosen brain survives every boot, and any
write to the keyring names its writer.

Field wound (2026-10-14): "I switched your /model to Claude Opus
5.5 last night and it seems you're back on Fable today?" The switch had
committed and survived one restart. Then a pytest run from the body's own shell
inherited AEDELGARD_DOTENV, and test_true_window's POST /api/model
claude-fable-5 silently rewrote the LIVE keyring (reproduced on a decoy copy).
Nothing logged it; at boot the ring overrode .env and nobody said the two
disagreed.

Locks: (1) the suite never inherits a live body (conftest); (2) every keyring
save leaves an audit line that names its caller and never a secret; (3) boot
warns when the ring and .env disagree about the model or provider; (4) a model
switch survives a reboot and leaves .env + BODY.md agreeing with the ring.
"""
import io
import json
import logging
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

AUDIT = "keyring-audit.jsonl"
SECRET = "<REDACTED:anthropic:2778b9>"


def _audit_lines(root: Path):
    p = root / AUDIT
    assert p.exists(), f"{AUDIT} must be written next to the ring on every save"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


# ── (1) isolation ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("name", ["AEDELGARD_DOTENV", "AEDELGARD_CONFIG_DIR",
                                  "AEDELGARD_DEBUG_DIR", "AEDELGARD_MEMORY_DIR",
                                  "AEDELGARD_DATA_DIR", "AGENT_MODEL",
                                  "ANTHROPIC_API_KEY"])
def test_suite_never_inherits_a_live_body(name):
    assert name not in os.environ, (
        f"{name} leaked into the test process: a test could write the live body")


# ── (2) the audit trail ──────────────────────────────────────────────────────

def _the_thief(dotenv, ring):
    from harness import local_keyring as lk
    return lk.save(dotenv, ring)


def _innocent_wrapper(dotenv, ring):
    return _the_thief(dotenv, ring)


def test_local_ring_save_writes_one_audit_line_without_secrets(tmp_path):
    from harness import local_keyring as lk
    dotenv = tmp_path / ".env"
    ring = {"anthropic": {"key": SECRET, "model": "claude-opus-5-5"}, "_active": "anthropic"}
    lk.save(dotenv, ring)
    ring["anthropic"]["model"] = "claude-fable-5"
    lk.save(dotenv, ring)
    lines = _audit_lines(tmp_path)
    assert len(lines) == 2
    for rec in lines:
        assert {"ts", "caller", "active", "models"} <= set(rec)
    assert lines[0]["active"] == "anthropic"
    assert lines[0]["models"] == {"anthropic": "claude-opus-5-5"}
    assert lines[1]["models"] == {"anthropic": "claude-fable-5"}
    raw = (tmp_path / AUDIT).read_text(encoding="utf-8")
    assert SECRET not in raw and "sk-ant" not in raw, "the audit must never carry a key"


def test_audit_caller_names_the_writer(tmp_path):
    dotenv = tmp_path / ".env"
    _innocent_wrapper(dotenv, {"local": {"base_url": "http://x/v1", "model": "m1"}, "_active": "local"})
    caller = _audit_lines(tmp_path)[-1]["caller"]
    assert "_the_thief" in caller and "_innocent_wrapper" in caller, caller
    assert "local_keyring" not in caller.split("<")[0], "the caller is who CALLED save, not save itself"


def test_cloud_ring_save_is_audited_too(tmp_path):
    from harness import keyring as kr
    dotenv = tmp_path / ".env"
    kr.save(dotenv, "aedk-test-0123456789", {"gemini": {"key": SECRET, "model": "gemini-x"}, "_active": "gemini"})
    rec = _audit_lines(Path(kr.keyring_path(dotenv)).parent)[-1]
    assert rec["models"] == {"gemini": "gemini-x"} and rec["active"] == "gemini"
    assert SECRET not in (Path(kr.keyring_path(dotenv)).parent / AUDIT).read_text(encoding="utf-8")


def test_audit_failure_never_blocks_the_save(tmp_path, monkeypatch):
    from harness import local_keyring as lk
    (tmp_path / AUDIT).mkdir()  # unwritable as a file
    dotenv = tmp_path / ".env"
    lk.save(dotenv, {"local": {"base_url": "http://x/v1", "model": "m2"}, "_active": "local"})
    assert lk.load(dotenv)["local"]["model"] == "m2"


# ── (2b) an inherited AGENT_MODEL is not authority either ────────────────────
# Field wound (2026-12-24): `if selected:` set AGENT_MODEL from the ring but
# never cleared it first, so a slot with no model left the OS environment's
# value in place — the one boot path that did not fail closed.

def test_inherited_agent_model_does_not_survive_a_slot_without_a_model(tmp_path):
    from harness import local_keyring as lk
    dotenv = tmp_path / ".env"
    lk.save(dotenv, {"anthropic": {"key": SECRET}, "_active": "anthropic"})
    env = {"AGENT_MODEL": "claude-opus-5-5", "AGENT_PROVIDER": "anthropic"}
    assert lk.hydrate_startup(dotenv, env) is True
    assert "AGENT_MODEL" not in env, (
        "a slot with no model must not inherit a model from the process "
        "environment: %r" % env.get("AGENT_MODEL"))


def test_inherited_agent_model_is_named_when_the_ring_disagrees(tmp_path, caplog):
    from harness import local_keyring as lk
    dotenv = tmp_path / ".env"
    lk.save(dotenv, {"anthropic": {"key": SECRET, "model": "claude-opus-5-6"},
                     "_active": "anthropic"})
    env = {"AGENT_MODEL": "claude-opus-5-5"}
    with caplog.at_level(logging.WARNING):
        assert lk.hydrate_startup(dotenv, env) is True
    assert env["AGENT_MODEL"] == "claude-opus-5-6", "the ring stays the boot authority"
    warned = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("inherited" in m and "claude-opus-5-5" in m for m in warned), warned


# ── (3) boot names a divergence ──────────────────────────────────────────────

def test_boot_warns_when_ring_and_dotenv_disagree(tmp_path, caplog):
    from harness import local_keyring as lk
    dotenv = tmp_path / ".env"
    lk.save(dotenv, {"local": {"base_url": "http://x/v1", "model": "ring-model"}, "_active": "local"})
    dotenv.write_text("AGENT_MODEL=dotenv-model\n", encoding="utf-8")
    env = {}
    with caplog.at_level(logging.WARNING):
        assert lk.hydrate_startup(dotenv, env) is True
    assert env["AGENT_MODEL"] == "ring-model", "the ring stays the boot authority"
    warned = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("ring-model" in m and "dotenv-model" in m for m in warned), warned


def test_boot_warns_when_ring_and_dotenv_disagree_on_provider(tmp_path, caplog):
    from harness import local_keyring as lk
    dotenv = tmp_path / ".env"
    lk.save(dotenv, {
        "anthropic": {"key": SECRET, "model": "claude-opus-5-5"},
        "gemini": {"key": "gem-test-key", "model": "gemini-4-argon"},
        "_active": "gemini",
    })
    dotenv.write_text("AGENT_PROVIDER=anthropic\nAGENT_MODEL=gemini-4-argon\n", encoding="utf-8")
    env = {}
    with caplog.at_level(logging.WARNING):
        assert lk.hydrate_startup(dotenv, env) is True
    assert env["AGENT_PROVIDER"] == "gemini", "the ring stays the boot authority for AGENT_PROVIDER"
    warned = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert any("AGENT_PROVIDER" in m and "anthropic" in m and "gemini" in m for m in warned), warned


def test_boot_is_silent_when_they_agree(tmp_path, caplog):
    from harness import local_keyring as lk
    dotenv = tmp_path / ".env"
    lk.save(dotenv, {"local": {"base_url": "http://x/v1", "model": "same"}, "_active": "local"})
    dotenv.write_text("AGENT_PROVIDER=local\nAGENT_MODEL=same\n", encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        lk.hydrate_startup(dotenv, {})
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING and ("same" in r.getMessage() or "local" in r.getMessage())]


# ── (4) a switch survives the reboot ─────────────────────────────────────────

@pytest.fixture
def tower(monkeypatch, tmp_path):
    monkeypatch.setattr(os, "environ", dict(os.environ))
    catalogue = {"models": [
        {"id": "chosen-brain", "provider": "local", "context_window": 1000000},
        {"id": "old-brain", "provider": "local", "context_window": 32000},
        {"id": "gemini-4-argon", "provider": "gemini", "context_window": 1000000}]}
    monkeypatch.setattr("urllib.request.urlopen",
                        lambda *a, **kw: io.BytesIO(json.dumps(catalogue).encode()))
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AGENT_PROVIDER", "local")
    monkeypatch.setenv("AGENT_MODEL", "old-brain")
    from harness import local_keyring as lk, testimony
    lk.save(tmp_path / ".env", {
        "local": {"base_url": "http://localhost:11434/v1", "model": "old-brain"},
        "gemini": {"key": "gem-test-key", "model": "gemini-4-argon"},
        "_active": "local",
    })
    (tmp_path / ".env").write_text("TOWER_PORT=8080\nAGENT_PROVIDER=local\nAGENT_MODEL=old-brain\n", encoding="utf-8")
    cfg_dir = tmp_path / "config"
    mem_dir = tmp_path / "memory"
    cfg_dir.mkdir(exist_ok=True)
    mem_dir.mkdir(exist_ok=True)
    testimony.write(cfg_dir, mem_dir)
    monkeypatch.setattr("harness.providers.make_provider", lambda vendor: SimpleNamespace(name=vendor))
    agent = SimpleNamespace(
        model="old-brain",
        provider=SimpleNamespace(name="local"),
        context_window=32000,
        history_token_budget=22400,
        memory=SimpleNamespace(config_dir=cfg_dir, memory_dir=mem_dir),
    )
    from tower.app import create_tower
    app = create_tower(agent=agent, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client(), agent, tmp_path / ".env"


def test_switch_survives_reboot_without_a_dotenv_mirror(tower):
    """THE FILE IS NOT THE MIRROR (sealed 2026-11-07): the reboot authority is
    the ring, not the file. This test used to require AGENT_MODEL=chosen-brain
    in .env; that mirror could only ever disagree with the ring, and did."""
    from harness import local_keyring as lk
    client, agent, dotenv = tower
    assert client.post("/api/model", json={"id": "chosen-brain"}).json["ok"]
    fresh = {}
    lk.hydrate_startup(dotenv, fresh)  # the next boot
    assert fresh["AGENT_MODEL"] == "chosen-brain"
    text = dotenv.read_text(encoding="utf-8")
    assert "AGENT_MODEL" not in text, text.splitlines()
    assert "AGENT_PROVIDER" not in text, "the ring answers both — no mirror"
    assert "TOWER_PORT=8080" in text.splitlines(), "overrides are preserved"
    assert _audit_lines(dotenv.parent)[-1]["models"]["local"] == "chosen-brain"


def test_cross_vendor_switch_updates_body_md_and_leaves_no_dotenv_mirror(tower):
    """Switching across vendors (/model gemini-4-argon) rewrites config/BODY.md
    so the mind's self-manifest reflects the new brain immediately without
    waiting for a reboot — and leaves NO provider/model mirror in .env (the ring
    carries the choice; superseded 2026-11-07, the file used to be written)."""
    from harness import local_keyring as lk
    client, agent, dotenv = tower
    body_md = agent.memory.config_dir / "BODY.md"
    assert "Provider:** local" in body_md.read_text(encoding="utf-8")
    assert "Model:** old-brain" in body_md.read_text(encoding="utf-8")

    resp = client.post("/api/model", json={"id": "gemini-4-argon", "provider": "gemini"})
    assert resp.json["ok"] is True

    lines = dotenv.read_text(encoding="utf-8").splitlines()
    assert not any(l.startswith(("AGENT_MODEL=", "AGENT_PROVIDER=")) for l in lines), lines

    updated_body = body_md.read_text(encoding="utf-8")
    assert "Provider:** gemini" in updated_body, updated_body
    assert "Model:** gemini-4-argon" in updated_body, updated_body

    # And next boot is completely silent (no divergence warning)
    fresh = {}
    assert lk.hydrate_startup(dotenv, fresh) is True
    assert fresh["AGENT_PROVIDER"] == "gemini"
    assert fresh["AGENT_MODEL"] == "gemini-4-argon"
