"""THE EUROPEAN DOOR (v0.25.2) — live-env parity for brain-switching.

Scar earned 2026-08-03: Operator switched the top-bar brain to
gpt-5.6-sol; the chip updated; agent.model swapped in memory; .env was
rewritten on disk. Then the mind asked its OWN subprocess "echo $AGENT_MODEL"
and got back ``gpt-5`` — the boot-time value, still cached in os.environ,
because ``_env_upsert`` only wrote to disk.

A subprocess spawned in the same turn as the switch inherits os.environ from
the running process. If os.environ is stale, the mind's own introspection
lies to itself, and it then confabulates on top of the stale echo.

The fix (this test locks it in): _env_upsert MUST mirror updates into
os.environ before writing .env. Both surfaces move together, or the wound
silently reopens.
"""
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402


@pytest.fixture
def isolated_env(monkeypatch, tmp_path):
    # Point the body at a throwaway config dir so _dotenv_path() writes here
    cfg = tmp_path / "config"
    cfg.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENT_MODEL", "boot-time-model")
    monkeypatch.setenv("AGENT_PROVIDER", "boot-time-provider")
    return tmp_path


def _upsert(tmp_path):
    """Instantiate a tower app just to reach into its _env_upsert closure."""
    from tower.app import create_tower
    agent = MagicMock()
    agent.memory = MagicMock()
    agent.memory.config_dir = str(tmp_path / "config")
    app = create_tower(agent, scheduler=MagicMock())
    # _env_upsert is nested inside create_tower — reach it via the running
    # /api/model handler, which uses it. Instead, we exercise the observable
    # invariant: after a POST /api/keys/inline the os.environ MUST reflect
    # the new key value.
    return app.test_client()


def test_env_upsert_mirrors_into_process_env(isolated_env, monkeypatch):
    """A model swap via /api/model MUST update os.environ['AGENT_MODEL'],
    not just .env on disk. Otherwise any subprocess spawned in the same
    turn (run_shell echoing $AGENT_MODEL) sees the stale boot value."""
    from tower.app import create_tower
    from harness.constitution import AUTHORITY  # noqa: F401 — force module load

    agent = MagicMock()
    agent.memory = MagicMock()
    agent.memory.config_dir = str(isolated_env / "config")
    # A model that maps to a wired provider so the swap actually completes
    agent.model = "claude-sonnet-5"
    agent.provider = MagicMock()
    agent.provider.name = "anthropic"
    agent._running_turns = set()  # else MagicMock auto-attr is truthy -> "a response is running"

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-fake-for-test")
    # 2026-10-22 (KEYRING LAW): the model switch now reads the LOCAL keyring
    # (local-keyring.enc beside the dotenv), not a bare ANTHROPIC_API_KEY — a
    # body with no local ring is told "Configure local provider credentials at
    # /keys first". Pin the dotenv into this test's temp dir and enroll an
    # anthropic slot so the SWAP path is exercised, not the credential gate.
    from harness import local_keyring as _lk
    _demoenv = isolated_env / ".env"
    monkeypatch.setenv("AEDELGARD_DOTENV", str(_demoenv))
    _lk.save(_demoenv, {
        "anthropic": {"key": "sk-ant-fake-for-test", "model": "claude-sonnet-5"},
        "_active": "anthropic",
    })

    app = create_tower(agent, scheduler=MagicMock())
    app.config["TESTING"] = True
    c = app.test_client()

    # Sanity: before the switch, os.environ still holds the boot value
    assert os.environ.get("AGENT_MODEL") == "boot-time-model"

    # Trigger a live model swap (same-vendor — no provider rebuild required)
    # 2026-10-22: was "claude-opus-5", which Aedelsten has since retired to
    # status="legacy" (hidden from the picker), so the pair no longer resolves
    # and the swap 400s. Use a currently-ACTIVE Anthropic id; the point of the
    # test is the env-mirror invariant, not any particular model.
    r = c.post("/api/model", json={"id": "claude-opus-5-5"})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert r.get_json().get("ok") is True

    # THE INVARIANT: os.environ mirrors the new value, not the boot value.
    # Before v0.25.2 THE EUROPEAN DOOR, this assertion failed — .env on
    # disk moved but the running process's env stayed at "boot-time-model",
    # so any subprocess the mind spawned inherited a lie about itself.
    assert os.environ.get("AGENT_MODEL") == "claude-opus-5-5", (
        "brain-switch did not update os.environ — a subprocess spawned "
        "in the same turn will see the stale boot value and the mind "
        "may confabulate on top of it."
    )
