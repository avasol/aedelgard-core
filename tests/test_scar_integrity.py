"""A scar must never be lost, truncated, or mistaken for another one.

Each test here reproduced a defect on 1.30.18-mind: a retired id was handed to
the next scar, an unreadable SCARS.md was replaced by a fresh seed, multi-line
text was cut at the first newline, and a second graft overwrote a draft.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from harness import graft, scars


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    cfg.mkdir()
    monkeypatch.setenv("AEDELGARD_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("AEDELGARD_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("AEDELGARD_SKILLS_DIR", str(tmp_path / "skills"))
    monkeypatch.delenv("AEDELGARD_SCARS_FILE", raising=False)
    monkeypatch.setattr(scars, "_current_corridor", lambda: "")
    monkeypatch.setattr(graft, "_gather_evidence", lambda text: [])
    return tmp_path


def _ids():
    return [s["id"] for s in scars.list_scars()]


def _flaky_reads(monkeypatch, failing: set[int]):
    """Make the numbered reads of SCARS.md (1-based) fail like a locked file."""
    real, seen = Path.read_text, {"n": 0}

    def read_text(self, *a, **k):
        if self.name == "SCARS.md":
            seen["n"] += 1
            if seen["n"] in failing:
                raise PermissionError("locked")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "read_text", read_text)


# ── an id names one wound, for ever ──────────────────────────────────


def test_a_retired_id_is_never_given_to_another_scar(env):
    scars.promote("Before A -> check a.")
    scars.promote("Before B -> check b.")
    scars.retire("S002", "graduated")
    assert scars.promote("Before C -> check c.").startswith("Promoted S003")
    assert _ids() == ["S001", "S003"]


def test_the_last_id_survives_an_emptied_tissue_and_older_retirements(env):
    for name in "ABC":
        scars.promote(f"Before {name} -> check.")
    for sid in ("S003", "S001", "S002"):
        scars.retire(sid, "done")
    assert scars.list_scars() == [] and scars.stable_block_text() is None
    assert scars.promote("Before D -> check.").startswith("Promoted S004")


def test_a_draft_stays_an_orphan_after_the_next_promotion(env):
    scars.promote("Before B -> check b.")
    graft.graft("S001", _draft_fn=lambda s, u: "# Skill: B (GRAFT DRAFT)")
    scars.retire("S001", "graduated")
    scars.promote("Before C -> check c.")
    draft = graft.list_drafts()[0]
    assert draft["orphan"] is True and draft["scar"] is None
    assert graft.bless(draft["slug"]).startswith("FAILED")


# ── the tissue is never wiped by a failed read ───────────────────────


@pytest.mark.parametrize("failing", [{1}, {2}, {1, 2, 3}])
@pytest.mark.parametrize("mutate", [
    lambda: scars.promote("Before D -> check."),
    lambda: scars.retire("S001", "done"),
    lambda: scars.amend("S001", "Before A -> check twice."),
])
def test_a_failed_read_never_costs_a_scar(env, monkeypatch, mutate, failing):
    for name in "ABC":
        scars.promote(f"Before {name} -> check.")
    with monkeypatch.context() as m:
        _flaky_reads(m, failing)
        out = mutate()
    left = _ids()
    assert len(left) == len(set(left)), "two scars share an id"
    expected = {"S001", "S002", "S003"} - ({"S001"} if out.startswith("Retired") else set())
    assert expected <= set(left), (out, left)


def test_promote_says_why_it_will_not_write_over_an_unreadable_file(env, monkeypatch):
    scars.promote("Before A -> check.")
    before = (env / "config" / "SCARS.md").read_bytes()
    with monkeypatch.context() as m:
        _flaky_reads(m, {1, 2, 3})
        assert scars.promote("Before B -> check.").startswith("FAILED")
    assert (env / "config" / "SCARS.md").read_bytes() == before


def test_a_write_that_fails_leaves_the_old_tissue_whole(env, monkeypatch):
    scars.promote("Before A -> check.")
    before = (env / "config" / "SCARS.md").read_bytes()

    def no_replace(*a, **k):
        raise OSError("disk full")

    with monkeypatch.context() as m:
        m.setattr("harness.atomic_write.os.replace", no_replace)
        with pytest.raises(OSError):
            scars.promote("Before B -> check.")
    assert (env / "config" / "SCARS.md").read_bytes() == before
    assert [p.name for p in (env / "config").iterdir()] == ["SCARS.md"]


# ── one scar is one whole line ───────────────────────────────────────


def test_multi_line_text_is_kept_whole_on_one_line(env):
    scars.promote("Before deploy ->\n  run the gate.")
    assert scars.list_scars()[0]["text"] == "Before deploy -> run the gate."
    scars.amend("S001", "Before deploy ->\r\nrun it twice.")
    assert scars.list_scars()[0]["text"] == "Before deploy -> run it twice."
    assert "run the gate" not in (env / "config" / "SCARS.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("marker", [scars.BEGIN, scars.END])
def test_text_carrying_a_marker_is_refused(env, marker):
    scars.promote("Before A -> check.")
    assert scars.promote(f"Before {marker} -> check.").startswith("REFUSED")
    assert scars.amend("S001", f"Before {marker} -> check.").startswith("REFUSED")
    assert [s["text"] for s in scars.list_scars()] == ["Before A -> check."]


def test_a_bracketed_corridor_does_not_hide_the_scar(env, monkeypatch):
    monkeypatch.setattr(scars, "_current_corridor", lambda: "fix [urgent] | db")
    scars.promote("Before A -> check a.")
    scars.promote("Before B -> check b.")
    assert _ids() == ["S001", "S002"]
    assert len(scars.scars_for_drone(corridor="fix [urgent] | db")) == 2


# ── a draft under review is not overwritten ──────────────────────────


def test_a_second_graft_keeps_the_reviewed_draft(env):
    scars.promote("Before A -> check.")
    graft.graft("S001", _draft_fn=lambda s, u: "# first")
    draft = next((env / "skills").glob("DRAFT_*.md"))
    draft.write_text(draft.read_text(encoding="utf-8") + "REVIEWED", encoding="utf-8")
    calls = []
    out = graft.graft("S001", _draft_fn=lambda s, u: calls.append(1) or "# second")
    assert out.startswith("REFUSED") and draft.stem in out
    assert calls == [], "the model was asked for a draft that could not be kept"
    assert "REVIEWED" in draft.read_text(encoding="utf-8")


def test_a_dismissed_draft_can_be_grafted_again(env):
    scars.promote("Before A -> check.")
    graft.graft("S001", _draft_fn=lambda s, u: "# first")
    graft.dismiss(graft.list_drafts()[0]["slug"])
    assert graft.graft("S001", _draft_fn=lambda s, u: "# second").startswith("Grafted")
