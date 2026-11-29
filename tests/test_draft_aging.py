"""I-016 — a DRAFT_ skill that ages without a bless-or-retire decision (2026-11-04).

The wound: `harness/graft.py` drafts a companion skill for every promoted scar
and then nothing watches it. I-001 closed the SAME class on 2026-09-09 with a
one-off hand review; it recurred — three drafts aged 33-40 days before a human
happened to look on 2026-11-03. The 2026-11-02 rule says it plainly:

    an item may not be 🟢 until it names the test that fails when the fix is
    reverted — or a MECHANISM WITH A TRIGGER.

These tests are that mechanism's guard. Two triggers, both real:

  1. THE BOOT AUDIT — a body that boots with an aged draft SAYS SO, in the log
     and in its own daily log, and never dies for it.
  2. THE GRAFT GATE — a new draft is REFUSED while an aged one is pending. The
     pile cannot grow while the decision is unmade. That is the "refuses" in
     the fix shape, with a trigger anyone can point at.

Run: python -m pytest tests/test_draft_aging.py -q
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from harness import graft, scars  # noqa: E402

_HEADER = (
    "<!-- GRAFT provenance: scar S099 (2026-01-01) | drafted {drafted} "
    "by naked prompt | evidence: 3 correction record(s) -->\n\n"
    "# Skill: thin — v0.1 (GRAFT DRAFT)\n\n## Steps\n1. nothing.\n"
)


@pytest.fixture()
def shed(tmp_path, monkeypatch):
    """A pretend body: its own skills/ and daily-log dir, isolated from the real one."""
    skills = tmp_path / "skills"
    skills.mkdir()
    memory = tmp_path / "memory"
    memory.mkdir()
    monkeypatch.setenv("AEDELGARD_SKILLS_DIR", str(skills))
    monkeypatch.setenv("AEDELGARD_MEMORY_DIR", str(memory))
    return skills, memory


def _plant(skills: Path, slug: str, *, days_old: int) -> Path:
    """A draft whose PROVENANCE header says it was drafted `days_old` days ago."""
    when = (datetime.now() - timedelta(days=days_old)).strftime("%Y-%m-%d %H:%M")
    p = skills / f"DRAFT_{slug}.md"
    p.write_text(_HEADER.format(drafted=when), encoding="utf-8")
    return p


def _daily_log(memory: Path) -> str:
    f = memory / f"{datetime.now().strftime('%Y-%m-%d')}.md"
    return f.read_text(encoding="utf-8") if f.is_file() else ""


# ── audit_drafts(): the pure read ──────────────────────────────────────────

def test_a_fresh_draft_is_not_aged(shed):
    skills, _ = shed
    _plant(skills, "fresh", days_old=1)
    assert graft.audit_drafts() == [], "yesterday's draft is not a wound"


def test_a_draft_past_the_window_is_named_with_its_age(shed):
    skills, _ = shed
    _plant(skills, "rotten", days_old=40)
    aged = graft.audit_drafts(max_age_days=14)
    assert [a["slug"] for a in aged] == ["DRAFT_rotten"]
    assert aged[0]["age_days"] == 40


def test_the_boundary_day_is_not_yet_aged(shed):
    """14 days old is inside a 14-day window; 15 is not. No off-by-one creep."""
    skills, _ = shed
    _plant(skills, "on-the-line", days_old=14)
    _plant(skills, "over-the-line", days_old=15)
    aged = graft.audit_drafts(max_age_days=14)
    assert [a["slug"] for a in aged] == ["DRAFT_over-the-line"]


def test_age_falls_back_to_mtime_when_the_header_is_missing(shed):
    """A hand-copied draft with no provenance still ages — never silently exempt."""
    skills, _ = shed
    p = skills / "DRAFT_no-header.md"
    p.write_text("# Skill: hand-made — v0.1 (GRAFT DRAFT)\n", encoding="utf-8")
    old = (datetime.now() - timedelta(days=30)).timestamp()
    import os
    os.utime(p, (old, old))
    aged = graft.audit_drafts(max_age_days=14)
    assert [a["slug"] for a in aged] == ["DRAFT_no-header"], \
        "a header-less draft escaped the aging check"


def test_a_blessed_skill_is_never_aged(shed):
    skills, _ = shed
    p = skills / "blessed.md"
    p.write_text("# Skill: real — v1.0 (blessed 2026-01-01)\n", encoding="utf-8")
    old = (datetime.now() - timedelta(days=400)).timestamp()
    import os
    os.utime(p, (old, old))
    assert graft.audit_drafts(max_age_days=14) == []


# ── the boot trigger ───────────────────────────────────────────────────────

def test_boot_audit_speaks_and_writes_the_daily_log(shed):
    skills, memory = shed
    _plant(skills, "rotting", days_old=40)
    msg = graft.boot_draft_audit(max_age_days=14)
    assert "DRAFT_rotting" in msg and "40" in msg
    assert "DRAFT_rotting" in _daily_log(memory), \
        "the boot audit must be audible in the mind's own daily log"


def test_boot_audit_is_silent_and_writes_nothing_when_clean(shed):
    skills, memory = shed
    _plant(skills, "fresh", days_old=2)
    assert graft.boot_draft_audit(max_age_days=14) == ""
    assert _daily_log(memory) == "", "a clean boot must leave no trace"


def test_boot_audit_never_raises_on_an_unreadable_dir(shed, monkeypatch):
    """Audibility must never block the boot — the same discipline as scar logging."""
    monkeypatch.setenv("AEDELGARD_SKILLS_DIR", "/definitely/not/here")
    assert graft.boot_draft_audit(max_age_days=14) == ""


# ── the graft gate: the pile cannot grow while the decision is unmade ──────

def _fake_scar():
    return [{"id": "S099", "text": "Before X -> Y.", "date": "2026-01-01",
             "corridor": ""}]


def _draft_ok(system, user):
    return "# Skill: new — v0.1 (GRAFT DRAFT)\n\n## Steps\n1. do it.\n"


def test_graft_refuses_to_add_a_draft_while_an_aged_one_is_pending(shed):
    skills, _ = shed
    _plant(skills, "rotting", days_old=40)
    with patch.object(scars, "list_scars", _fake_scar), \
         patch.object(graft, "_gather_evidence", lambda t: []):
        out = graft.graft("S099", _draft_fn=_draft_ok)
    assert out.startswith("REFUSED"), f"the pile was allowed to grow: {out}"
    assert "DRAFT_rotting" in out, "the refusal must name the draft that blocks it"
    assert len(list(skills.glob("DRAFT_*.md"))) == 1, "a new draft was written anyway"


def test_graft_still_drafts_when_everything_is_fresh(shed):
    skills, _ = shed
    _plant(skills, "fresh", days_old=1)
    with patch.object(scars, "list_scars", _fake_scar), \
         patch.object(graft, "_gather_evidence", lambda t: []):
        out = graft.graft("S099", _draft_fn=_draft_ok)
    assert out.startswith("Grafted"), f"a fresh shed must still draft: {out}"
    assert len(list(skills.glob("DRAFT_*.md"))) == 2


def test_the_gate_can_be_waived_by_the_human(shed, monkeypatch):
    """Eyes open: AEDELGARD_DRAFT_MAX_AGE_DAYS=0 disables the aging gate entirely."""
    skills, _ = shed
    monkeypatch.setenv("AEDELGARD_DRAFT_MAX_AGE_DAYS", "0")
    _plant(skills, "rotting", days_old=400)
    with patch.object(scars, "list_scars", _fake_scar), \
         patch.object(graft, "_gather_evidence", lambda t: []):
        out = graft.graft("S099", _draft_fn=_draft_ok)
    assert out.startswith("Grafted"), "the opt-out did not waive the gate"


def test_the_window_is_read_from_the_environment(shed, monkeypatch):
    skills, _ = shed
    monkeypatch.setenv("AEDELGARD_DRAFT_MAX_AGE_DAYS", "3")
    _plant(skills, "four-days", days_old=4)
    aged = graft.audit_drafts()
    assert [a["slug"] for a in aged] == ["DRAFT_four-days"]
