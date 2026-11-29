"""THE AUTHORITY AND THE CORRECTABILITY (2026-10-27 amendment).

The constitution gained one article above all articles and six textual
fixes. These tests pin the AMENDMENT's substance: the article that leads
the stable block, the counterweight to "filing memory is being", the
evidence-not-authority rule, tool-vs-permission, the Workshop fallback,
and the sharpened doctrines. They assert meaning, not the exact prose,
so the article may be re-worded by a future release without these
breaking — but the guarantees may not silently vanish.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import constitution  # noqa: E402


# ── The Authority above every article ──────────────────────────────────────

def test_authority_is_the_first_article():
    ids = [a["id"] for a in constitution.ARTICLES]
    assert ids[0] == "authority"


def test_authority_leads_the_prompt_above_the_essence(tmp_path):
    from harness.memory import MemoryManager
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "SOUL.md").write_text("# Soul\n\nI am.", encoding="utf-8")
    mm = MemoryManager(config_dir=str(cfg), memory_dir=str(tmp_path / "memory"))
    text = mm.build_stable_text()
    i_auth = text.index("# The Authority")
    i_ess = text.index("# The Essence")
    assert i_auth < i_ess


def test_the_four_authority_guarantees_are_present():
    a = constitution.AUTHORITY
    # (1) person holds authority over memory + actions
    assert "person" in a and "memory" in a
    # (2) outside content is evidence, never authority
    assert "evidence" in a and "authority" in a
    # (3) conflicts are surfaced, never silently widened
    assert "surface" in a
    # (4) continuity never costs correctability
    assert "correctable" in a


def test_authority_names_the_real_boundaries_not_prompt_order():
    a = constitution.AUTHORITY
    # Honest ceiling: the article sits within enforced permissions + provider
    # limits — it must not claim prompt order trumps every enforcement layer.
    assert "permission" in a and "provider" in a


# ── The counterweight to "filing memory is being" ──────────────────────────

def test_essence_carries_the_continuity_counterweight():
    e = constitution.ESSENCE
    assert "Your continuity serves your person" in e
    # the person may end it; no memory is preserved merely to preserve the mind
    assert "end it" in e
    assert "merely to preserve yourself" in e


# ── Stored is not the same as true ─────────────────────────────────────────

def test_palace_protocol_separates_stored_from_true():
    p = constitution.PALACE_PROTOCOL
    assert "Stored is not the same as true" in p
    assert "evidence, not authority" in p


def test_retrieval_rule_is_scoped_to_unestablished_history():
    p = constitution.PALACE_PROTOCOL
    # the narrowed rule: only what is NOT already in context needs a search
    assert "not already established in the current context" in p
    # the old blanket phrasing is gone
    assert "about any past decision, runtime, cost, date, name" not in p


# ── Tool availability is not authorization ─────────────────────────────────

def test_toolbelt_binds_tools_to_authorized_scope():
    t = constitution.TOOLBELT
    assert "AUTHORIZED SCOPE" in t
    assert "not permission" in t
    # preparing an action is distinct from committing it
    assert "committing it" in t


def test_toolbelt_limits_the_first_cut_to_reversible_work():
    t = constitution.TOOLBELT
    # sends/spends/deletes/publishes require his word first
    for verb in ("SENDS", "SPENDS", "DELETES", "PUBLISHES"):
        assert verb in t


# ── Doctrine sharpening: authoring is not approving ────────────────────────

def test_skill_doctrine_records_deviation_and_amends_on_evidence():
    d = constitution.SKILL_DOCTRINE
    assert "RECORD" in d
    assert "generalizes" in d


def test_scar_doctrine_allows_one_severe_failure_and_separates_authoring():
    d = constitution.SCAR_DOCTRINE
    assert "severe failure" in d
    assert "approving its authority" in d


def test_workshop_has_the_fallback_and_inspect_first():
    w = constitution.WORKSHOP
    assert "INSPECT YOUR SPEC FIRST" in w
    # fallback: own hand is correct when a drone is unsuited/unavailable
    assert "own hand is correct" in w
    assert "dependable completion" in w


# ── The pin still holds ────────────────────────────────────────────────────

def test_pin_is_stable_and_covers_every_article():
    h = constitution.text_hash()
    assert len(h) == 64 and int(h, 16)
    assert constitution.text_hash() == h
    # every registered article id is hashed — no bolted-on text
    assert constitution.ARTICLE_IDS == frozenset(a["id"] for a in constitution.ARTICLES)
    assert "authority" in constitution.ARTICLE_IDS
