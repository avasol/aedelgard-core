"""THE DELTA INSPECTOR — acceptance tests (docs/SPEC_delta_inspector.md §6).

Written before the build (red first). These are PROTECTED: the implementation job
may not edit this file.

Hermetic: no network, no provider call, no live keyring, no live palace. The pure
core in harness/delta.py is exercised directly; the Tower routes are driven through
a stub agent, in the manner the suite already uses.

The point of the feature: the provider ring already holds two relations over the
same entities that DISAGREE — the ladder's first fallback rung is the most
expensive brain on the ring. The page's job is to compute and show that, never to
decide it.
"""
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


# ── the live case, as plain data ────────────────────────────────────────────
def _live_case():
    """Ladder order and cost order disagree (read from the live Tower 2026-11-02)."""
    rung_labels = [
        "nebius:<primary>",
        "anthropic:claude-fable-5-1",     # rung 2, but $10/1M — the dearest
        "gemini:gemini-3.1-pro-preview",  # rung 3, but $2/1M
    ]
    models = [
        {"id": "DeepSeek-V4.1-Flash", "provider": "nebius",
         "cost": {"input_per_1m": 0.15, "output_per_1m": 0.30},
         "availability": "configured"},
        {"id": "claude-fable-5-1", "provider": "anthropic",
         "cost": {"input_per_1m": 10.0, "output_per_1m": 50.0},
         "availability": "configured"},
        {"id": "gemini-3.1-pro-preview", "provider": "gemini",
         "cost": {"input_per_1m": 2.0, "output_per_1m": 12.0},
         "availability": "configured"},
    ]
    return rung_labels, "DeepSeek-V4.1-Flash", models


def _agreeing_case():
    """Ladder order == cost order. Must report NO divergence."""
    rung_labels = [
        "nebius:<primary>",
        "anthropic:claude-fable-5-1",
        "gemini:gemini-3.1-pro-preview",
    ]
    models = [
        {"id": "DeepSeek-V4.1-Flash", "provider": "nebius",
         "cost": {"input_per_1m": 0.15}, "availability": "configured"},
        {"id": "claude-fable-5-1", "provider": "anthropic",
         "cost": {"input_per_1m": 2.0}, "availability": "configured"},
        {"id": "gemini-3.1-pro-preview", "provider": "gemini",
         "cost": {"input_per_1m": 10.0}, "availability": "configured"},
    ]
    return rung_labels, "DeepSeek-V4.1-Flash", models


# ── the pure core ───────────────────────────────────────────────────────────
def test_pure_module_exists_and_parses_rung_labels():
    from harness import delta

    assert delta.parse_rung("anthropic:claude-fable-5-1") == "claude-fable-5-1"
    assert delta.parse_rung("gemini:gemini-3.1-pro-preview") == "gemini-3.1-pro-preview"
    # '<primary>' means "whatever brain this body is running"
    assert delta.parse_rung("nebius:<primary>", "DeepSeek-V4.1-Flash") == "DeepSeek-V4.1-Flash"


def test_agreeing_relations_report_no_divergence():
    from harness import delta

    rungs, primary, models = _agreeing_case()
    out = delta.build(rungs, primary, models)

    assert out["divergences"] == []
    assert all(not r["diverges"] for r in out["rows"])


def test_polarity_inversion_is_computed_and_names_both_sides():
    from harness import delta

    rungs, primary, models = _live_case()
    out = delta.build(rungs, primary, models)

    inv = [d for d in out["divergences"] if d["kind"] == "polarity_inversion"]
    assert len(inv) == 1, f"expected exactly one inversion, got {out['divergences']}"

    d = inv[0]
    # it must name BOTH relations and BOTH entities — never one side only
    assert {d["a"], d["b"]} == {"runtime", "economics"}
    assert {d["left"], d["right"]} == {"anthropic:claude-fable-5-1",
                                       "gemini:gemini-3.1-pro-preview"}
    # and the two rows involved must be flagged
    flagged = {r["id"] for r in out["rows"] if r["diverges"]}
    assert {"anthropic:claude-fable-5-1", "gemini:gemini-3.1-pro-preview"} <= flagged


def test_ranks_are_assigned_per_column_not_globally():
    from harness import delta

    rungs, primary, models = _live_case()
    out = delta.build(rungs, primary, models)
    by_id = {r["id"]: r for r in out["rows"]}

    # runtime ranks follow the ladder
    assert by_id["anthropic:claude-fable-5-1"]["ranks"]["runtime"] == 2
    assert by_id["gemini:gemini-3.1-pro-preview"]["ranks"]["runtime"] == 3
    # economics ranks follow cost, cheapest first — the disagreement in one place
    assert by_id["anthropic:claude-fable-5-1"]["ranks"]["economics"] == 3
    assert by_id["gemini:gemini-3.1-pro-preview"]["ranks"]["economics"] == 2


def test_unpriced_entity_is_excluded_from_ranking_and_carries_no_divergence():
    from harness import delta

    rungs, primary, models = _live_case()
    # an entity on the ladder with no price at all
    rungs = rungs + ["mistral:some-unpriced-model"]
    models = models + [{"id": "some-unpriced-model", "provider": "mistral",
                        "availability": "configured"}]  # no 'cost'

    out = delta.build(rungs, primary, models)
    row = next(r for r in out["rows"] if r["id"] == "mistral:some-unpriced-model")

    assert row["ranks"]["economics"] is None, "unpriced must not be ranked"
    assert row["diverges"] is False, "an unranked entity cannot diverge"
    # the exclusion must be stated, not silent
    assert any("unpriced" in n.lower() or "excluded" in n.lower() for n in out["notes"])


def test_a_column_with_fewer_than_two_rankables_yields_no_divergence_and_says_why():
    from harness import delta

    rungs = ["nebius:<primary>", "anthropic:claude-fable-5-1"]
    models = [
        {"id": "DeepSeek-V4.1-Flash", "provider": "nebius",
         "cost": {"input_per_1m": 0.15}, "availability": "configured"},
        {"id": "claude-fable-5-1", "provider": "anthropic",
         "availability": "configured"},  # no cost -> economics has 1 rankable
    ]
    out = delta.build(rungs, "DeepSeek-V4.1-Flash", models)

    assert out["divergences"] == []
    assert any("economics" in n for n in out["notes"]), out["notes"]


def test_build_never_raises_on_junk():
    from harness import delta

    for bad in ([], None, ["nonsense:rung"], [{"id": None}]):
        try:
            out = delta.build(bad or [], None, bad if isinstance(bad, list) else [])
        except Exception as e:  # pragma: no cover - this is the assertion
            pytest.fail(f"delta.build raised on junk {bad!r}: {e}")
        assert isinstance(out, dict) and "rows" in out and "divergences" in out


def test_availability_relation_present_and_reads_note():
    from harness import delta

    rungs, primary, models = _live_case()
    out = delta.build(rungs, primary, models)
    assert "availability" in out["relations"]
    row = next(r for r in out["rows"] if r["id"] == "anthropic:claude-fable-5-1")
    assert row["values"]["availability"] == "configured"


# ── the routes ──────────────────────────────────────────────────────────────
def _tower(monkeypatch):
    import tempfile
    from tower.app import create_tower

    root = Path(tempfile.mkdtemp(prefix="aed-delta-test-"))
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "memory").mkdir(parents=True, exist_ok=True)

    class _Mem:
        config_dir = str(root / "config")
        memory_dir = str(root / "memory")

    class _Rung:
        def __init__(self, label):
            self.label = label

    class _Prov:
        name = "fallback"
        _active = 0
        _rungs = [_Rung("nebius:<primary>"),
                  _Rung("anthropic:claude-fable-5-1"),
                  _Rung("gemini:gemini-3.1-pro-preview")]
        active_label = "nebius:<primary>"

    class _Agent:
        memory = _Mem()
        provider_name = "fallback"
        provider = _Prov()
        model = "DeepSeek-V4.1-Flash"
        conversations = {}          # / needs this; without it / 500s for an unrelated reason
        context_window = 1000000
        history_token_budget = 150000
        history_max_messages = 1000

    with patch("urllib.request.urlopen", side_effect=OSError("no net")):
        with patch("harness.melious_discovery.load_cache", return_value=[]):
            app = create_tower(agent=_Agent(), scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


def test_api_delta_returns_200_with_the_contract(monkeypatch):
    c = _tower(monkeypatch)
    r = c.get("/api/delta")
    assert r.status_code == 200
    d = r.get_json()
    for key in ("relations", "rows", "divergences", "generated_at"):
        assert key in d, f"missing {key} in {d}"
    assert isinstance(d["rows"], list)
    assert isinstance(d["divergences"], list)


def test_api_delta_survives_a_failing_model_payload(monkeypatch):
    """A broken source must yield an honest empty state, never a 500."""
    c = _tower(monkeypatch)
    with patch("harness.delta.build", side_effect=RuntimeError("boom")):
        r = c.get("/api/delta")
    assert r.status_code == 200
    d = r.get_json()
    assert d["rows"] == []
    assert d.get("error")


def test_delta_page_is_read_only_by_construction(monkeypatch):
    """The page must contain no control that changes anything."""
    c = _tower(monkeypatch)
    r = c.get("/delta")
    assert r.status_code == 200
    html = r.get_data(as_text=True).lower()
    assert "<form" not in html, "the delta page must not contain a form"
    assert "<input" not in html, "the delta page must not contain inputs"
    assert "<button" not in html, "the delta page must not contain buttons"


def test_delta_page_renders_a_table(monkeypatch):
    c = _tower(monkeypatch)
    html = c.get("/delta").get_data(as_text=True).lower()
    assert "<table" in html, "the pinned-rows view is a table"


def test_delta_is_linked_from_the_status_page():
    # Re-aimed 2026-11-27: the old home page, whose dev nav linked this view, is retired.
    # The Status page links it now (tests/test_status_page_browser.py opens it).
    from pathlib import Path
    js = (Path(__file__).resolve().parent.parent / "tower" / "static" / "signal-status.js").read_text(encoding="utf-8")
    assert '"/delta"' in js, "the Status page must link the delta view"


# ── amendments 2026-11-02: the row set is the pinned set; the value carries its reason ──
def test_row_set_is_exactly_the_pinned_set_never_wider():
    """The frame is the ladder's entities; the catalogue only supplies relations.

    Amendment to §2.1 after artifact c50b1c08c0f4: appending every catalogue row
    put 118 unranked, never-diverging rows beside a 3-row pinned set on the live
    body (measured 121 rows). The pinned set must be exactly what is shown.
    """
    from harness import delta

    rungs, primary, models = _live_case()
    # the catalogue knows models that are NOT on the ladder
    models = models + [
        {"id": "claude-opus-5-5", "provider": "anthropic",
         "cost": {"input_per_1m": 15.0}, "availability": "needs_configuration"},
        {"id": "gpt-6-luna", "provider": "openai",
         "cost": {"input_per_1m": 3.0}, "availability": "configured"},
    ]

    out = delta.build(rungs, primary, models)
    ids = [r["id"] for r in out["rows"]]

    assert len(ids) == len(rungs), (
        f"expected the pinned set only ({len(rungs)}), got {len(ids)}: {ids}")
    assert "claude-opus-5-5" not in ids, "an off-ladder catalogue row is not an entity of this frame"
    assert "gpt-6-luna" not in ids


def test_availability_reason_is_carried_verbatim():
    """§2.4: a relation carries its reason. 'configured' alone asserts too much.

    Every live source row carries an availability_note ('Configured; account
    model access not verified.'). Amendment to §2.2 after c50b1c08c0f4, which read
    availability and discarded the note entirely.
    """
    from harness import delta

    rungs, primary, models = _live_case()
    note = "Configured; account model access not verified."
    for m in models:
        m["availability_note"] = note

    out = delta.build(rungs, primary, models)
    row = next(r for r in out["rows"] if r["id"] == "anthropic:claude-fable-5-1")

    assert row["values"]["availability"] == "configured"
    assert row["values"].get("availability_note") == note, (
        "the source's own reason must survive into the payload, verbatim")


def test_availability_reason_absent_when_the_source_has_none():
    """No note in the source ⇒ no invented note. Absent, not empty-string."""
    from harness import delta

    rungs, primary, models = _live_case()  # these rows carry no availability_note
    out = delta.build(rungs, primary, models)
    row = next(r for r in out["rows"] if r["id"] == "anthropic:claude-fable-5-1")
    assert not row["values"].get("availability_note")


# ── amendment 2026-11-02 (second): the row id is a name, not a trick ─────────
def test_row_id_is_a_plain_label_and_obeys_the_hash_invariant():
    """§3.1's contract shows "id" as a plain string equal to the rung label.

    Artifact b704464a81e5 returned a str *subclass* that claims equality with the
    bare catalogue id but hashes as the rung label — so `bare in {row_id}` was
    False while `row_id == bare` was True. Equal objects must hash equal, or every
    set/dict lookup keyed on the id silently misses. The id is a NAME: one string,
    honest under ==, hash() and JSON.
    """
    from harness import delta

    rungs, primary, models = _live_case()
    out = delta.build(rungs, primary, models)
    row = next(r for r in out["rows"] if r["label"] == "anthropic:claude-fable-5-1")

    assert row["id"] == "anthropic:claude-fable-5-1"
    # the hash invariant: equal values MUST hash equally, both directions
    assert hash(row["id"]) == hash("anthropic:claude-fable-5-1")
    assert "anthropic:claude-fable-5-1" in {row["id"]}
    assert {row["id"]: 1}["anthropic:claude-fable-5-1"] == 1
    # one identity, not two: the id must not also equal a DIFFERENT string
    assert row["id"] != "claude-fable-5-1", (
        "the id names the pinned entity by its label, not by a second alias")


def test_payload_is_json_round_trip_stable():
    """The route jsonify()s this: it must survive JSON and still be lookupable."""
    import json
    from harness import delta

    rungs, primary, models = _live_case()
    payload = delta.build(rungs, primary, models)
    back = json.loads(json.dumps(payload))

    by_id = {r["id"]: r for r in back["rows"]}
    assert "anthropic:claude-fable-5-1" in by_id
    assert by_id["anthropic:claude-fable-5-1"]["ranks"]["runtime"] == 2


# ── amendment 2026-11-02 (third): the page must RENDER the value and its reason ──
def test_delta_page_renders_the_value_with_its_reason(monkeypatch):
    """§2.2: "the page must render it with the value" — asserted on the HTML.

    Found by LOOKING at the rendered page, 2026-11-02. The template read
    `r.values.availability_note`, and Jinja resolves attribute lookup on a dict to
    the dict's own METHOD named `values` — so `r.values` was the bound
    `<built-in method values of dict object>`, which is TRUTHY, and every cell
    fell through to the "unknown" branch while the note rendered as nothing.
    The whole availability column was dead on the live page.

    Twenty-two tests were green because every one of them read the CORE payload
    (`delta.build`). Not one looked at what the template actually emitted — the
    core was right and the page still lied. This test renders the page.
    """
    from harness import delta as delta_mod

    c = _tower(monkeypatch)
    note = "Configured; account model access not verified."
    _real_build = delta_mod.build   # capture BEFORE patching, or the fake recurses

    def _fake_build(rung_labels, primary_model, models):
        out = _real_build(
            ["nebius:<primary>", "anthropic:claude-fable-5-1",
             "gemini:gemini-3.1-pro-preview"],
            "DeepSeek-V4.1-Flash",
            [{"id": "claude-fable-5-1", "provider": "anthropic",
              "cost": {"input_per_1m": 10.0},
              "availability": "configured", "availability_note": note},
             {"id": "gemini-3.1-pro-preview", "provider": "gemini",
              "cost": {"input_per_1m": 2.0},
              "availability": "configured", "availability_note": note},
             {"id": "DeepSeek-V4.1-Flash", "provider": "nebius",
              "cost": {"input_per_1m": 0.15},
              "availability": "configured", "availability_note": note}])
        out["generated_at"] = "2026-11-02T00:00:00Z"
        return out

    monkeypatch.setattr(delta_mod, "build", _fake_build)

    html = c.get("/delta").get_data(as_text=True)

    assert note in html, (
        "the source's own reason must be RENDERED, not merely carried in the payload")
    assert "configured" in html, "the availability value itself must render"
    assert "built-in method" not in html, (
        "a dict method leaked into the page — Jinja's dict attribute lookup trap")
    assert html.count(note) == 3, "every pinned row carries its reason"
