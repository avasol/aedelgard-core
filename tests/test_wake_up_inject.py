"""Acceptance tests for palace wake-up injection in MemoryManager.build_dynamic_text.

Regression guard for Item #5: harness/memory.py previously called
``palace.read_wake_up_text(hall=...)`` while ``palace.read_wake_up_text()``
accepts no arguments, silently swallowing TypeError and disabling wake-up
injection on every prompt build.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import palace  # noqa: E402
from harness.memory import MemoryManager  # noqa: E402


def _make_manager(tmp_path: Path) -> MemoryManager:
    cfg = tmp_path / "config"
    mem = tmp_path / "memory"
    cfg.mkdir(parents=True, exist_ok=True)
    mem.mkdir(parents=True, exist_ok=True)
    return MemoryManager(config_dir=cfg, memory_dir=mem)


def test_build_dynamic_text_injects_wake_up_via_real_read_wake_up_text(monkeypatch, tmp_path):
    """Real palace.read_wake_up_text() (zero args) must inject the cached wake-up text."""
    wake_file = tmp_path / "wake_up.md"
    wake_file.write_text(
        "Wake-up text (L0 + L1)\n====\n## L0\nCore identity fact.\n## L1\nActive focus.",
        encoding="utf-8",
    )
    monkeypatch.setenv("PALACE_WAKE_UP_FILE", str(wake_file))
    monkeypatch.setenv("PALACE_WAKE_UP_INJECT", "1")
    monkeypatch.setattr(palace, "drawer_count", lambda: 10)

    mm = _make_manager(tmp_path)
    dynamic = mm.build_dynamic_text()

    assert "# Memory Palace — Wake-Up" in dynamic
    assert "Core identity fact." in dynamic
    assert "Active focus." in dynamic


def test_build_dynamic_text_respects_wake_up_opt_out(monkeypatch, tmp_path):
    """PALACE_WAKE_UP_INJECT=0 must suppress wake-up injection even when the file exists."""
    wake_file = tmp_path / "wake_up.md"
    wake_file.write_text("## L0\nShould not appear when opted out.", encoding="utf-8")
    monkeypatch.setenv("PALACE_WAKE_UP_FILE", str(wake_file))
    monkeypatch.setenv("PALACE_WAKE_UP_INJECT", "0")
    monkeypatch.setattr(palace, "drawer_count", lambda: 10)

    mm = _make_manager(tmp_path)
    dynamic = mm.build_dynamic_text()

    assert "# Memory Palace — Wake-Up" not in dynamic
    assert "Should not appear when opted out." not in dynamic
