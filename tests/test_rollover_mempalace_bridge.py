"""Acceptance tests for MemPalace 3.12 AAAK rollover bridge and corridor recall."""

from __future__ import annotations

import builtins
from pathlib import Path

from harness import rollover


def _sample_messages() -> list[dict]:
    return [
        {"role": "user", "content": "Investigate the frozen python expansion bug in scar_predicates.py."},
        {
            "role": "assistant",
            "content": (
                "Confirmed: on packaged AppImage bodies sys.executable points to the frozen "
                "binary, causing silent false-PASS verdicts on predicate checks."
            ),
        },
        {"role": "user", "content": "Dispatch a worker drone convoy to fix both scar_predicates.py and scars.py."},
        {
            "role": "assistant",
            "content": (
                "Dispatched convoy scar-predicates-fixes with acceptance tests. Both jobs passed "
                "and 172 scar/predicate tests are green on the branch."
            ),
        },
        {"role": "user", "content": "Push the branch and open a pull request."},
        {"role": "assistant", "content": "Opened PR #158 and started watching CI."},
        {"role": "user", "content": "Proceed with the rollover upgrade next."},
        {"role": "assistant", "content": "Ready to upgrade rollover with AAAK and corridor recall."},
    ]


def test_default_bridge_uses_mempalace_dialect_aaak_when_available():
    msgs = _sample_messages()[:4]
    summary = rollover._default_bridge(msgs)
    assert isinstance(summary, str) and summary.strip()
    # AAAK output from mempalace.dialect.Dialect uses pipe-delimited symbolic segments
    assert "|" in summary, f"expected AAAK pipe-delimited output, got: {summary!r}"
    assert len(summary) <= 1200


def test_default_bridge_falls_back_gracefully_when_dialect_unavailable(monkeypatch):
    real_import = builtins.__import__

    def block_dialect(name, *args, **kwargs):
        if name == "mempalace.dialect" or name.startswith("mempalace.dialect."):
            raise ImportError("simulated missing mempalace.dialect")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", block_dialect)

    msgs = _sample_messages()[:4]
    summary = rollover._default_bridge(msgs)
    assert isinstance(summary, str) and summary.startswith("💬 ")


def test_build_corridor_recall_returns_empty_on_missing_palace(tmp_path):
    out = rollover.build_corridor_recall(tmp_path / "no-such-palace", wing="project", corridor="main")
    assert out == ""


def test_build_carry_injects_corridor_recall_inside_rollover_header():
    msgs = _sample_messages()
    recall_text = "- [harness] scar_predicates frozen python bug fixed in PR #158."
    carry = rollover.build_carry(
        msgs,
        keep=2,
        bridge=lambda _older: "AAAK|scar_predicates|PR#158",
        corridor_recall=recall_text,
    )
    assert carry, "expected non-empty carry"
    header = carry[0]["content"][0]["text"]
    assert header.startswith("[SYSTEM:ROLLOVER]")
    assert "journal" in header
    assert "palace_search" in header
    assert "AAAK|scar_predicates|PR#158" in header
    assert recall_text in header
