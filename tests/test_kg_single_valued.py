"""Single-valued KG predicates keep ONE current value (harness/kg_single.py).

Behavioural tests against the installed mempalace KnowledgeGraph, so they hold
on the patched 3.8 KG (which settles this inside add_triple) and on upstream
3.12 (where harness/kg_single.py settles it with kg.supersede()).
"""
from mempalace.knowledge_graph import KnowledgeGraph

from harness.kg_single import add_fact


def _current(kg, subject, predicate):
    return sorted(r["object"] for r in kg.query_entity(subject)
                  if r["predicate"] == predicate and r["current"])


def _all(kg, subject, predicate):
    return sorted(r["object"] for r in kg.query_entity(subject)
                  if r["predicate"] == predicate)


def test_restating_a_name_closes_the_old_one(tmp_path):
    kg = KnowledgeGraph(db_path=str(tmp_path / "kg.sqlite3"))
    add_fact(kg, "mind", "named_self", "Jaina", valid_from="2026-05-01")
    add_fact(kg, "mind", "named_self", "Ellie", valid_from="2026-06-01")
    add_fact(kg, "mind", "named_self", "Jaina", valid_from="2026-07-01")
    assert _current(kg, "mind", "named_self") == ["Jaina"]
    # History is kept: the Ellie chapter is closed, not deleted.
    assert "Ellie" in _all(kg, "mind", "named_self")


def test_an_older_value_filed_late_does_not_become_current(tmp_path):
    kg = KnowledgeGraph(db_path=str(tmp_path / "kg.sqlite3"))
    add_fact(kg, "mind", "current_model", "opus", valid_from="2026-09-01")
    add_fact(kg, "mind", "current_model", "sonnet", valid_from="2026-08-01")
    assert _current(kg, "mind", "current_model") == ["opus"]
    assert _all(kg, "mind", "current_model") == ["opus", "sonnet"]


def test_a_fact_with_no_date_wins_as_now(tmp_path):
    kg = KnowledgeGraph(db_path=str(tmp_path / "kg.sqlite3"))
    add_fact(kg, "mind", "goes_by", "Gal", valid_from="2026-01-01")
    add_fact(kg, "mind", "goes_by", "Galadriel")
    assert _current(kg, "mind", "goes_by") == ["Galadriel"]


def test_restating_the_same_value_is_a_no_op(tmp_path):
    kg = KnowledgeGraph(db_path=str(tmp_path / "kg.sqlite3"))
    first = add_fact(kg, "mind", "named_self", "Ellie", valid_from="2026-06-01")
    again = add_fact(kg, "mind", "named_self", "Ellie", valid_from="2026-06-02")
    assert first == again
    assert _all(kg, "mind", "named_self") == ["Ellie"]


def test_multi_valued_predicates_accumulate(tmp_path):
    kg = KnowledgeGraph(db_path=str(tmp_path / "kg.sqlite3"))
    add_fact(kg, "operator", "likes", "tea", valid_from="2026-01-01")
    add_fact(kg, "operator", "likes", "rain", valid_from="2026-02-01")
    assert _current(kg, "operator", "likes") == ["rain", "tea"]


def test_palace_kg_add_goes_through_the_rule(tmp_path, monkeypatch):
    from harness import palace
    monkeypatch.setattr(palace, "_kg_path", lambda: str(tmp_path / "kg.sqlite3"))
    palace.kg_add("mind", "named_self", "Jaina", valid_from="2026-05-01")
    palace.kg_add("mind", "named_self", "Ellie", valid_from="2026-06-01")
    kg = KnowledgeGraph(db_path=str(tmp_path / "kg.sqlite3"))
    assert _current(kg, "mind", "named_self") == ["Ellie"]
