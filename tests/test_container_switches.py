"""Acceptance tests for Section 5 Headless Container & Pinning Switches.

Covers `docs/SPEC_tool_hook.md` §4:
1. `AEDELGARD_NO_SELF_UPDATE=1` disables `_perform_mind_update()` and prevents
   `_apply_staged_mind()` from mutating the pinned Mind on boot.
2. Keyless local brain (`AGENT_PROVIDER=local` + `LOCAL_BASE_URL` in
   `os.environ`, even without a pre-baked `.env` file) passes `is_first_run()`
   (`False`), so the body boots straight to `/chat` instead of `/setup`.
3. Headless container mode (`AEDELGARD_NO_TRAY=1` or `AEDELGARD_HEADLESS=1`
   with `TOWER_HOST=0.0.0.0` in `os.environ`) preserves `TOWER_HOST=0.0.0.0`
   in `prepare_environment()` instead of overwriting it with `127.0.0.1`.
4. `AEDELGARD_OFFLINE=1` suppresses outbound network calls in
   `/api/setup/palantir` and `/api/mind/update` refuses when
   `AEDELGARD_NO_SELF_UPDATE=1`.
"""

from __future__ import annotations

import os
from pathlib import Path

import sys
_COMMON = Path(__file__).resolve().parents[1] / 'packaging' / 'common'
if str(_COMMON) not in sys.path:
    sys.path.insert(0, str(_COMMON))
import body_launch as bl  # noqa: E402


def test_no_self_update_switch_blocks_update_check_and_staged_swap(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_NO_SELF_UPDATE", "1")
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path))

    # 1. _perform_mind_update() must not hit the network and must return (None, ...)
    ver, msg = bl._perform_mind_update()
    assert ver is None
    assert "AEDELGARD_NO_SELF_UPDATE" in msg or "disabled" in msg.lower()

    # 2. _apply_staged_mind() must leave mind.next untouched when AEDELGARD_NO_SELF_UPDATE=1
    mind_dir = tmp_path / "mind"
    mind_next = tmp_path / "mind.next"
    mind_dir.mkdir()
    mind_next.mkdir()
    (mind_dir / ".version").write_text("1.28.100-mind\n", encoding="utf-8")
    (mind_next / ".version").write_text("1.28.999-mind\n", encoding="utf-8")

    bl._apply_staged_mind(tmp_path)
    assert (mind_dir / ".version").read_text(encoding="utf-8").strip() == "1.28.100-mind"


def test_shell_update_mind_respects_no_self_update_and_offline(tmp_path, monkeypatch):
    import shell as sh

    called = []

    def _forbid_network(*args, **kwargs):
        called.append(args)
        raise OSError("network disabled in test")

    monkeypatch.setattr(sh.urllib.request, "urlopen", _forbid_network)

    mind_dir = tmp_path / "mind"
    mind_dir.mkdir()
    (mind_dir / ".version").write_text("1.28.178-local\n", encoding="utf-8")

    for var in ("AEDELGARD_NO_SELF_UPDATE", "AEDELGARD_OFFLINE"):
        for val in ("1", "true", "YES"):
            monkeypatch.delenv("AEDELGARD_NO_SELF_UPDATE", raising=False)
            monkeypatch.delenv("AEDELGARD_OFFLINE", raising=False)
            monkeypatch.setenv(var, val)
            got = sh._update_mind(tmp_path)
            assert got == mind_dir
            assert (mind_dir / ".version").read_text(encoding="utf-8").strip() == "1.28.178-local"
            assert called == [], f"shell._update_mind hit network when {var}={val!r}"

    # When no mind dir exists yet, still skip network and return None (frozen fallback)
    empty_dir = tmp_path / "empty_data"
    empty_dir.mkdir()
    monkeypatch.delenv("AEDELGARD_OFFLINE", raising=False)
    monkeypatch.setenv("AEDELGARD_NO_SELF_UPDATE", "1")
    assert sh._update_mind(empty_dir) is None
    assert called == [], "shell._update_mind hit network with no local mind when pinned"


def test_shell_update_mind_false_flag_does_not_skip(tmp_path, monkeypatch):
    import shell as sh

    called = []

    def _record_urlopen(*args, **kwargs):
        called.append(args)
        raise OSError("simulated offline error")

    monkeypatch.setattr(sh.urllib.request, "urlopen", _record_urlopen)
    monkeypatch.delenv("AEDELGARD_OFFLINE", raising=False)
    monkeypatch.setenv("AEDELGARD_NO_SELF_UPDATE", "false")

    assert sh._update_mind(tmp_path) is None
    assert len(called) == 1


def test_keyless_local_brain_in_environ_passes_first_run_without_dotenv(tmp_path, monkeypatch):
    # Clean directory with no .env on disk yet (typical fresh container mount)
    monkeypatch.setenv("AGENT_PROVIDER", "local")
    monkeypatch.setenv("LOCAL_BASE_URL", "http://127.0.0.1:11434/v1")

    assert bl.is_first_run(tmp_path) is False


def test_keyless_local_base_url_in_dotenv_passes_first_run(tmp_path, monkeypatch):
    for var in ("AGENT_PROVIDER", "LOCAL_BASE_URL", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    (tmp_path / ".env").write_text(
        "AGENT_PROVIDER=local\nLOCAL_BASE_URL=http://localhost:11434/v1\n",
        encoding="utf-8",
    )
    assert bl.is_first_run(tmp_path) is False


def test_headless_container_preserves_tower_host_0_0_0_0(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AEDELGARD_NO_TRAY", "1")
    monkeypatch.setenv("TOWER_HOST", "0.0.0.0")

    bl.prepare_environment(defer_seed=True)
    assert os.environ.get("TOWER_HOST") == "0.0.0.0"


def test_desktop_default_still_forces_loopback_when_not_headless(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AEDELGARD_NO_TRAY", raising=False)
    monkeypatch.delenv("AEDELGARD_HEADLESS", raising=False)
    monkeypatch.setenv("TOWER_HOST", "0.0.0.0")

    bl.prepare_environment(defer_seed=True)
    assert os.environ.get("TOWER_HOST") == "127.0.0.1"
