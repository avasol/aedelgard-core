"""THE FILE IS NOT THE MIRROR — .env holds overrides, the ring holds the brain.

Sealed 2026-11-07 by the keeper's own question: "Do we actually need .env
right now other than a possible override?"

The wound this locks shut: two writers kept a second copy of the brain
selection on disk — `local_keyring.write_config` (ring-driven: AGENT_PROVIDER
plus, for a few vendors, a model line) and the Tower's /api/model switch
(AGENT_MODEL + AGENT_PROVIDER, "CARRY AGREEMENT FORWARD"). The ring is the
authority at boot (`hydrate_startup`), so the copies could only ever disagree
with it — and every disagreement arrived as a boot warning the keeper could
do nothing about. On the live body 2026-11-07 the file said `nebius` while the
ring carried the same value only by luck of the last switch.

After this cut the file carries what it is good at:
  · the keeper's overrides (TOWER_*, MORNING_TIME, HERALD_TEXT, MODE, SIGNER_*)
  · AEDELGARD_AEDK + AEDELGARD_BROKER_URL — the way back to the sealed ring
and nothing that answers a question the ring already answers.

The aedk line staying is deliberate and asserted here: its removal from the
LIVE body is the keeper's word to give, not this writer's.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness import local_keyring as lk  # noqa: E402

SELECTION = ("AGENT_PROVIDER", "AGENT_MODEL")


def _names(path: Path) -> list[str]:
    return [l.split("=", 1)[0].strip()
            for l in path.read_text(encoding="utf-8").splitlines()
            if "=" in l and not l.lstrip().startswith("#")]


def _lines(path: Path) -> list[str]:
    return [l for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


# ── (1) the writer stops emitting the selection ──────────────────────────────

def test_write_config_emits_no_selection_lines(tmp_path):
    dotenv = tmp_path / ".env"
    lk.save(dotenv, {"openai": {"key": "synthetic", "model": "m"}, "_active": "openai"})
    lk.write_config(dotenv, lk.load(dotenv))
    names = _names(dotenv)
    assert "AGENT_PROVIDER" not in names, names
    assert "AGENT_MODEL" not in names, names
    # The overrides the launcher/Tower still read from the file survive.
    assert "TOWER_HOST" in names and "TOWER_PORT" in names, names


def test_write_config_strips_a_stale_selection_but_keeps_every_override(tmp_path):
    """The live body's exact shape, 2026-11-07: real settings + two stale lines."""
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "TOWER_HOST=0.0.0.0\n"
        "TOWER_PORT=8080\n"
        "AGENT_MODEL=deepseek-ai/DeepSeek-V4.1-Flash\n"
        "AGENT_PROVIDER=nebius\n"
        "AEDELGARD_MORNING_TIME=08:00\n"
        "AEDELGARD_HERALD_TEXT=hello\n"
        "AEDELGARD_MODE=server\n"
        "AEDELGARD_SIGNER_INSTANCE=i-abc\n"
        "AEDELGARD_AEDK=aedk_synthetic_key\n"
        "AEDELGARD_BROKER_URL=https://hq.aedelgard.com\n",
        encoding="utf-8")
    lk.save(dotenv, {"nebius": {"key": "nk", "model": "nm"}, "_active": "nebius"})
    lk.write_config(dotenv, lk.load(dotenv))
    names = _names(dotenv)
    for gone in SELECTION:
        assert gone not in names, names
    for kept in ("TOWER_HOST", "TOWER_PORT", "AEDELGARD_MORNING_TIME",
                 "AEDELGARD_HERALD_TEXT", "AEDELGARD_MODE",
                 "AEDELGARD_SIGNER_INSTANCE", "AEDELGARD_BROKER_URL"):
        assert kept in names, f"{kept} is an override, not a mirror — it must stay"
    text = dotenv.read_text(encoding="utf-8")
    assert "AEDELGARD_MORNING_TIME=08:00" in text
    assert "AEDELGARD_MODE=server" in text


def test_write_config_strips_vendor_model_and_endpoint_mirrors(tmp_path):
    """brain_env_lines emits ANTHROPIC_MODEL / OPENAI_BASE_URL / <SLOT>_MODEL;
    every one of them is a mirror of a ring fact, so none may survive."""
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "TOWER_PORT=8080\n"
        "ANTHROPIC_MODEL=claude-old\n"
        "OPENAI_MODEL=gpt-old\n"
        "OPENAI_BASE_URL=http://localhost:11434/v1\n"
        "NEBIUS_MODEL=old-brain\n"
        "ANTHROPIC_API_KEY=sk-stale-plaintext\n",
        encoding="utf-8")
    lk.save(dotenv, {"openai": {"key": "ok", "model": "gpt-new"}, "_active": "openai"})
    lk.write_config(dotenv, lk.load(dotenv))
    text = dotenv.read_text(encoding="utf-8")
    for gone in ("ANTHROPIC_MODEL", "OPENAI_MODEL", "OPENAI_BASE_URL",
                 "NEBIUS_MODEL", "ANTHROPIC_API_KEY", "sk-stale-plaintext"):
        assert gone not in text, f"{gone} must not survive write_config"


def test_the_aedk_and_broker_lines_survive_the_cleanup(tmp_path):
    """The way back is never collateral: this writer may not drop the plaintext
    root. Its removal from the live body is the keeper's decision, not ours."""
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "TOWER_PORT=8080\nAGENT_PROVIDER=nebius\n"
        "AEDELGARD_AEDK=aedk_synthetic_key\n"
        "AEDELGARD_BROKER_URL=https://hq.aedelgard.com\n",
        encoding="utf-8")
    lk.save(dotenv, {"nebius": {"key": "nk"}, "_active": "nebius"})
    lk.write_config(dotenv, lk.load(dotenv))
    text = dotenv.read_text(encoding="utf-8")
    assert "AEDELGARD_AEDK=aedk_synthetic_key" in text, text
    assert "AEDELGARD_BROKER_URL=https://hq.aedelgard.com" in text, text
    assert "AGENT_PROVIDER" not in text, text


# ── (2) boot is unchanged — the ring was always the authority ────────────────

def test_boot_is_silent_and_correct_without_selection_lines(tmp_path, caplog):
    import logging
    dotenv = tmp_path / ".env"
    lk.save(dotenv, {"nebius": {"key": "nk", "model": "nm"}, "_active": "nebius"})
    dotenv.write_text("TOWER_PORT=8080\n", encoding="utf-8")
    env = {}
    with caplog.at_level(logging.WARNING):
        assert lk.hydrate_startup(dotenv, env) is True
    assert env["AGENT_PROVIDER"] == "nebius"
    assert env["AGENT_MODEL"] == "nm"
    warned = [r.getMessage() for r in caplog.records
              if r.levelno >= logging.WARNING and "divergence" in r.getMessage()]
    assert not warned, warned


# ── (3) no writer re-adds the mirror after a choice is made ──────────────────

@pytest.fixture
def tower(tmp_path, monkeypatch):
    import os
    monkeypatch.setattr(os, "environ", dict(os.environ))
    import io
    catalogue = {"models": [
        {"id": "chosen-brain", "provider": "local", "context_window": 1000000},
        {"id": "old-brain", "provider": "local", "context_window": 32000},
        {"id": "gemini-4-argon", "provider": "gemini", "context_window": 1000000}]}
    monkeypatch.setattr("urllib.request.urlopen",
                        lambda *a, **kw: io.BytesIO(json.dumps(catalogue).encode()))
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AGENT_PROVIDER", "local")
    monkeypatch.setenv("AGENT_MODEL", "old-brain")
    lk.save(tmp_path / ".env", {
        "local": {"base_url": "http://localhost:11434/v1", "model": "old-brain"},
        "gemini": {"key": "gem-test-key", "model": "gemini-4-argon"},
        "_active": "local",
    })
    (tmp_path / ".env").write_text(
        "TOWER_PORT=8080\nAGENT_PROVIDER=local\nAGENT_MODEL=old-brain\n",
        encoding="utf-8")
    monkeypatch.setattr("harness.providers.make_provider",
                        lambda vendor: SimpleNamespace(name=vendor))
    agent = SimpleNamespace(model="old-brain", provider=SimpleNamespace(name="local"),
                            context_window=32000, history_token_budget=22400,
                            memory=None)
    from tower.app import create_tower
    app = create_tower(agent=agent, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client(), agent, tmp_path / ".env"


def test_switch_writes_no_mirror_and_the_ring_carries_the_choice(tower):
    client, agent, dotenv = tower
    assert client.post("/api/model", json={"id": "chosen-brain"}).json["ok"]
    text = dotenv.read_text(encoding="utf-8")
    for gone in SELECTION:
        assert gone not in text, f"the switch re-added {gone}:\n{text}"
    assert "TOWER_PORT=8080" in text, "overrides are preserved"
    fresh = {}
    assert lk.hydrate_startup(dotenv, fresh) is True
    assert fresh["AGENT_MODEL"] == "chosen-brain", "the ring is the authority"
    assert lk.load(dotenv)["_active"] == "local"


def test_cross_vendor_switch_also_leaves_the_file_clean(tower):
    client, agent, dotenv = tower
    assert client.post("/api/model",
                       json={"id": "gemini-4-argon", "provider": "gemini"}).json["ok"]
    text = dotenv.read_text(encoding="utf-8")
    for gone in SELECTION:
        assert gone not in text, f"the switch re-added {gone}:\n{text}"
    fresh = {}
    assert lk.hydrate_startup(dotenv, fresh) is True
    assert fresh["AGENT_PROVIDER"] == "gemini"
    assert fresh["AGENT_MODEL"] == "gemini-4-argon"


# ── (4) withdrawing a brain leaves no orphaned selection on disk ─────────────

@pytest.fixture
def local_client(tmp_path, monkeypatch):
    import os
    monkeypatch.setattr(os, "environ", dict(os.environ))
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AGENT_PROVIDER", "openai")
    (tmp_path / "consent.json").write_text(json.dumps({"accepted": True}))
    lk.save(tmp_path / ".env", {"openai": {"key": "sk-initial"}, "_active": "openai"})
    (tmp_path / ".env").write_text("TOWER_PORT=8080\nAGENT_PROVIDER=openai\n",
                                   encoding="utf-8")
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client(), tmp_path


def test_withdrawing_the_active_provider_leaves_no_selection_line(local_client):
    c, root = local_client
    with patch("httpx.get", return_value=MagicMock(status_code=200)):
        assert c.post("/api/keys", json={"id": "gemini",
                                         "key": "synthetic-google-key"}).status_code == 200
    r = c.delete("/api/keys/openai")
    assert r.status_code == 200, r.json
    text = (root / ".env").read_text(encoding="utf-8")
    assert "AGENT_PROVIDER" not in text, (
        "the ring is the marker of 'no brain chosen'; the file names none:\n" + text)
    assert "openai" not in text
    assert c.get("/api/keys").json["active"] == "unconfigured"
