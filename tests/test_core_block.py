"""THE CORE: config/CORE.md rides every turn as its own small layer, after the
armoury, even when Long-term memory and Project context are switched off; it is
hard-capped so it can never regrow into MEMORY.md."""
from __future__ import annotations

import logging

from _prompt_body import make_body
from harness.memory import CORE_MAX_BYTES
from harness.prompt_studio import PromptStudioStore, quickset_included


def test_core_rides_under_the_persona_quickset_and_last_in_the_stable_block():
    root, m = make_body()
    PromptStudioStore(root).set_included(quickset_included("persona"))
    parts = m._stable_parts()
    assert [lid for lid, _ in parts][-1] == "core"
    assert "Companion: Tester. Wants brevity." in parts[-1][1]
    assert "User Name: Tester" not in m.build_stable_text()      # MEMORY.md stays off
    assert "## CORE.md" not in m.build_stable_text()              # never twice via Project context


def test_core_switches_off_and_an_absent_file_adds_nothing():
    root, m = make_body()
    PromptStudioStore(root).set_included({"core": False})
    assert "Companion: Tester" not in m.build_stable_text()
    PromptStudioStore(root).set_included({"core": True})
    (root / "config" / "CORE.md").unlink()
    assert "core" not in {lid for lid, _ in m._stable_parts()}


def test_core_over_its_cap_is_cut_and_warned_once(caplog):
    root, m = make_body()
    (root / "config" / "CORE.md").write_text("å" * CORE_MAX_BYTES, encoding="utf-8")  # 2 bytes each
    with caplog.at_level(logging.WARNING, logger="aedelgard.memory"):
        first = m._core_text()
        m._core_text()
    body = first.split("\n\n", 1)[1]
    assert body.startswith("å" * (CORE_MAX_BYTES // 2))
    assert "å" * (CORE_MAX_BYTES // 2 + 1) not in body
    assert "over its 2048-byte cap" in body
    assert sum("over its" in r.getMessage() for r in caplog.records) == 1
