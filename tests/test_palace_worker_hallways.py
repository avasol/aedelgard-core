"""Tests for skipping O(N^2) hallway recomputation during incremental mines.

In mempalace 3.8.0, ``miner._mine_impl()`` unconditionally calls
``compute_hallways_for_wing(wing, col=collection)`` at the end of every
``mine`` invocation — even a 1-file incremental mine.  On large palaces
(100k+ drawers), that paginates the entire collection via
``col.get(limit=5000, offset=offset, include=["metadatas"])``, allocates
gigabytes of RAM, and times out in an infinite retry loop.

``harness.palace_worker.run`` must suppress ``compute_hallways_for_wing``
during incremental ``mine`` requests unless explicitly opted in via
``AEDELGARD_COMPUTE_HALLWAYS=1``, restore the original function after the
call, and leave non-``mine`` commands and fake-CLI test doubles unaffected.
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from harness import palace_worker


def _install_fake_mempalace(
    monkeypatch: pytest.MonkeyPatch,
    *,
    with_hallways_module: bool = True,
    with_miner_module: bool = True,
) -> dict[str, object]:
    """Install lightweight fake ``mempalace`` submodules in ``sys.modules``."""
    state: dict[str, object] = {
        "hallway_calls": 0,
        "cli_calls": [],
        "hallway_result": None,
    }

    def orig_compute_hallways(wing: str, col=None, **kwargs):
        state["hallway_calls"] = int(state["hallway_calls"]) + 1
        return [{"wing": wing, "entity_a": "a", "entity_b": "b"}]

    pkg = types.ModuleType("mempalace")
    cli = types.ModuleType("mempalace.cli")

    def fake_cli_main():
        state["cli_calls"].append(list(sys.argv))
        miner_mod = sys.modules.get("mempalace.miner")
        if miner_mod is not None and hasattr(miner_mod, "compute_hallways_for_wing"):
            state["hallway_result"] = miner_mod.compute_hallways_for_wing(
                "agent", col=object()
            )

    cli.main = fake_cli_main
    monkeypatch.setitem(sys.modules, "mempalace", pkg)
    monkeypatch.setitem(sys.modules, "mempalace.cli", cli)

    if with_miner_module:
        miner = types.ModuleType("mempalace.miner")
        miner.compute_hallways_for_wing = orig_compute_hallways
        monkeypatch.setitem(sys.modules, "mempalace.miner", miner)
        state["miner"] = miner
    else:
        monkeypatch.delitem(sys.modules, "mempalace.miner", raising=False)

    if with_hallways_module:
        hallways = types.ModuleType("mempalace.hallways")
        hallways.compute_hallways_for_wing = orig_compute_hallways
        monkeypatch.setitem(sys.modules, "mempalace.hallways", hallways)
        state["hallways"] = hallways
    else:
        monkeypatch.delitem(sys.modules, "mempalace.hallways", raising=False)

    state["orig_fn"] = orig_compute_hallways
    return state


def test_incremental_mine_skips_hallway_recompute_and_restores(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Default ``mine`` skips ``compute_hallways_for_wing`` and restores it after."""
    monkeypatch.delenv("AEDELGARD_COMPUTE_HALLWAYS", raising=False)
    state = _install_fake_mempalace(monkeypatch)

    palace_worker.run({"args": ["mine", str(tmp_path / "batch")], "palace": str(tmp_path)})

    assert state["hallway_calls"] == 0
    assert state["hallway_result"] == []
    assert len(state["cli_calls"]) == 1
    # Original function must be restored after run() exits.
    assert state["miner"].compute_hallways_for_wing is state["orig_fn"]
    assert state["hallways"].compute_hallways_for_wing is state["orig_fn"]


def test_incremental_mine_honours_opt_in_env_var(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``AEDELGARD_COMPUTE_HALLWAYS=1`` allows hallway recomputation to run."""
    monkeypatch.setenv("AEDELGARD_COMPUTE_HALLWAYS", "1")
    state = _install_fake_mempalace(monkeypatch)

    palace_worker.run({"args": ["mine", str(tmp_path / "batch")], "palace": str(tmp_path)})

    assert state["hallway_calls"] == 1
    assert state["hallway_result"] == [{"wing": "agent", "entity_a": "a", "entity_b": "b"}]


def test_non_mine_command_does_not_patch_hallways(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Non-``mine`` CLI commands (e.g. ``status``) must not alter ``compute_hallways_for_wing``."""
    monkeypatch.delenv("AEDELGARD_COMPUTE_HALLWAYS", raising=False)
    state = _install_fake_mempalace(monkeypatch)

    palace_worker.run({"args": ["status"], "palace": str(tmp_path)})

    assert state["hallway_calls"] == 1


def test_incremental_mine_tolerates_missing_miner_or_hallways_modules(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Fake or older mempalace packages without miner/hallways submodules must not crash."""
    monkeypatch.delenv("AEDELGARD_COMPUTE_HALLWAYS", raising=False)
    state = _install_fake_mempalace(
        monkeypatch, with_hallways_module=False, with_miner_module=False
    )

    palace_worker.run({"args": ["mine", str(tmp_path / "batch")], "palace": str(tmp_path)})

    assert len(state["cli_calls"]) == 1
