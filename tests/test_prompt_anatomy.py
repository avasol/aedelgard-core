"""THE PROMPT, MEASURED — harness/prompt_anatomy.py, the layer pieces in
harness/memory.py, the quicksets, and the Tower routes that serve them.

The rule under test: every size is exact and adds up to the text the body
really assembles; every token figure is an estimate with a stated basis; a
switch in the prompt manager changes the prompt and nothing else."""
from __future__ import annotations

import json

import pytest

from _prompt_body import TOOLS, make_body, make_tower
from harness import prompt_anatomy
from harness.prompt_studio import OPTIONAL_LAYERS, QUICKSETS, PromptStudioStore, match_quickset, quickset_included

SEP = prompt_anatomy.SEP


# ── the pieces are the prompt ────────────────────────────────────────────────

def test_the_pieces_join_to_exactly_the_text_that_is_sent():
    _, m = make_body()
    assert SEP.join(t for _, t in m._stable_parts()) == m.build_stable_text()
    dyn = m.build_dynamic_text()
    assert SEP.join(t for _, t in m._dynamic_parts())[:-8] == dyn[:-8]      # all but the clock's seconds
    assert [lid for lid, _ in m._dynamic_parts()][-1] == "clock"


def test_every_stable_piece_carries_a_known_layer_id_and_doctrine_leads():
    _, m = make_body()
    ids = [lid for lid, _ in prompt_anatomy.group(m._stable_parts())]
    assert ids[:2] == ["root_line", "constitution"]
    assert set(ids) <= {"root_line", "constitution"} | set(OPTIONAL_LAYERS)
    assert {"soul", "memory", "skills_index", "body_truths"} <= set(ids)


@pytest.mark.parametrize("layer", ["scars", "soul", "extensions", "memory", "project_context",
                                   "body_truths", "skills_index", "armory_index"])
def test_switching_a_stable_layer_off_removes_exactly_its_pieces(layer):
    root, m = make_body()
    before = m._stable_parts()
    PromptStudioStore(root).set_included({layer: False})
    after = m._stable_parts()
    assert after == [p for p in before if p[0] != layer]
    assert m.build_stable_text() == SEP.join(t for _, t in after)
    assert m._stable_parts(every=True) == before                            # still measurable while off


def test_the_constitution_and_the_root_line_cannot_be_switched_off():
    root, m = make_body()
    with pytest.raises(ValueError):
        PromptStudioStore(root).set_included({"constitution": False})
    with pytest.raises(KeyError):
        PromptStudioStore(root).set_included({"nonsense": False})
    (root / "config" / "prompt_studio.json").write_text(
        json.dumps({"included": {"constitution": False, "root_line": False}}), encoding="utf-8")
    assert [lid for lid, _ in prompt_anatomy.group(m._stable_parts())][:2] == ["root_line", "constitution"]


# ── quicksets ────────────────────────────────────────────────────────────────

def test_raw_is_doctrine_alone_and_full_is_everything():
    root, m = make_body()
    everything = m.build_stable_text()
    PromptStudioStore(root).set_included(quickset_included("raw"))
    assert {lid for lid, _ in m._stable_parts()} == {"root_line", "constitution"}
    assert "Daily Log" not in m.build_dynamic_text()
    PromptStudioStore(root).set_included(quickset_included("persona"))
    assert {lid for lid, _ in m._stable_parts()} == {"root_line", "constitution", "soul"}
    PromptStudioStore(root).set_included(quickset_included("full"))
    assert m.build_stable_text() == everything and "Daily Log" in m.build_dynamic_text()


def test_a_quickset_is_recognised_and_a_custom_mix_is_not():
    for q in QUICKSETS:
        assert match_quickset(quickset_included(q["id"])) == q["id"]
    assert match_quickset({}) == "full"
    assert match_quickset(dict(quickset_included("raw"), memory=True)) is None
    with pytest.raises(KeyError):
        quickset_included("nope")


def test_the_older_store_sees_what_the_prompt_manager_applied():
    root, _ = make_body()
    older = PromptStudioStore(root)
    PromptStudioStore(root).set_included({"soul": False})
    assert {c["id"]: c["included"] for c in older.list_components()}["soul"] is False


# ── the measurement ──────────────────────────────────────────────────────────

def _build(m, excluded=(), **kw):
    return prompt_anatomy.build(m._stable_parts(every=True), m._dynamic_parts(), set(excluded), tools=TOOLS, **kw)


def test_sizes_are_exact_and_add_up_to_the_assembled_text():
    _, m = make_body()
    a = _build(m)
    stable = [r for r in a["layers"] if r["side"] == "stable" and r["chars"]]
    assert a["totals"]["stable_chars"] == len(m.build_stable_text())
    assert sum(r["chars"] for r in stable) + len(SEP) * (len(stable) - 1) == len(m.build_stable_text())
    soul = next(r for r in a["layers"] if r["id"] == "soul")
    assert soul["chars"] == len("# Soul\n\nI am a test mind, curious and plain-spoken.\n") and len(soul["sha12"]) == 12
    assert soul["bytes"] >= soul["chars"] and soul["switchable"] and not soul["locked"]
    assert next(r for r in a["layers"] if r["id"] == "constitution")["locked"]
    assert a["tools"] == {"count": 2, "chars": len(json.dumps(TOOLS, ensure_ascii=False)),
                          "est_tokens": len(json.dumps(TOOLS, ensure_ascii=False)) // 4}


def test_a_layer_switched_off_is_still_measured_but_not_counted():
    _, m = make_body()
    full, lean = _build(m), _build(m, excluded={"soul"})
    soul = next(r for r in lean["layers"] if r["id"] == "soul")
    assert soul["included"] is False and soul["chars"] > 0
    assert lean["totals"]["stable_chars"] == full["totals"]["stable_chars"] - soul["chars"] - len(SEP)
    assert lean["active_quickset"] is None and full["active_quickset"] == "full"


def test_an_empty_layer_is_listed_with_nothing_and_unread_logs_say_so():
    root, m = make_body()
    a = _build(m)
    ext = next(r for r in a["layers"] if r["id"] == "extensions")
    assert ext["chars"] == 0 and ext["est_tokens"] == 0
    PromptStudioStore(root).set_included({"daily_context": False})
    a = _build(m, excluded={"daily_context"})
    daily = next(r for r in a["layers"] if r["id"] == "daily_context")
    assert daily["chars"] is None and daily["est_tokens"] is None and daily["included"] is False
    assert a["layers"][-1]["id"] == "clock"


def test_token_estimates_state_their_basis_and_follow_the_provider():
    none = prompt_anatomy.calibration([])
    assert none["ratio"] is None and "not calibrated" in none["basis"]
    recs = [{"usage": {"input_tokens": 10, "cache_read": 1400, "cache_write": 90},
             "system_est_tokens": 600, "messages_est_tokens": 300, "tools_est_tokens": 100},
            {"usage": {"input_tokens": 0, "cache_read": 3000}, "system_est_tokens": 600, "messages_est_tokens": 400}]
    cal = prompt_anatomy.calibration(recs)
    assert cal == {"ratio": 1.5, "samples": 1, "tools_counted": True, "basis": cal["basis"]}   # only the call with tools traced
    old = prompt_anatomy.calibration(recs[1:])
    assert old["ratio"] == 3.0 and not old["tools_counted"] and "not traced" in old["basis"]
    _, m = make_body()
    a = _build(m, records=recs)
    soul = next(r for r in a["layers"] if r["id"] == "soul")
    assert soul["est_tokens"] == round(soul["chars"] / 4 * 1.5)


def test_the_cache_is_described_only_as_far_as_the_harness_knows():
    last = {"ts": "2026-11-17T14:00:00+00:00"}
    at = prompt_anatomy._epoch(last["ts"])
    warm = prompt_anatomy.cache_state(last, "1h", at + 600, "aaa", "aaa")
    assert warm["warm"] and warm["warm_until"] == at + 3600 and warm["prefix"] == "unchanged"
    cold = prompt_anatomy.cache_state(last, None, at + 600, "bbb", "aaa")
    assert not cold["warm"] and cold["ttl_seconds"] == 300 and cold["prefix"] == "changed"
    never = prompt_anatomy.cache_state(None, "1h", at, "aaa", None)
    assert never["warm"] is False and never["warm_until"] is None and never["prefix"] == "unknown"


# ── the Tower ────────────────────────────────────────────────────────────────

def test_the_anatomy_route_reports_the_body_and_the_last_call():
    _, m, client = make_tower()
    a = client.get("/api/prompt/anatomy").get_json()
    assert a["totals"]["stable_chars"] == len(m.build_stable_text())
    assert a["last_call"]["usage"] == {"input_tokens": 2, "cache_read": 9200, "cache_write": 0, "output_tokens": 300}
    assert [h["write"] for h in a["history"]] == [4000, 0, 0]                # oldest first
    assert a["calibration"]["samples"] == 3 and a["calibration"]["tools_counted"]
    assert a["cache"]["prefix"] == "unchanged" and a["context_window"] == 200000
    assert [q["id"] for q in a["quicksets"]] == ["raw", "persona", "working", "full"]


def test_reading_copying_and_downloading_give_the_real_text():
    _, m, client = make_tower()
    assert client.get("/api/prompt/layer/soul").get_json()["text"].startswith("# Soul")
    assert json.loads(client.get("/api/prompt/layer/tools").get_json()["text"]) == TOOLS
    whole = client.get("/api/prompt/layer/all").get_json()["text"]
    assert whole.startswith(m.build_stable_text()[:200]) and "Current date/time:" in whole
    dl = client.get("/api/prompt/download")
    assert dl.mimetype == "text/plain" and "attachment" in dl.headers["Content-Disposition"]
    assert dl.get_data(as_text=True)[:200] == whole[:200]
    assert client.get("/api/prompt/layer/nonsense").status_code == 404


def test_applying_a_quickset_changes_the_prompt_and_says_the_prefix_moved():
    _, m, client = make_tower()
    before = m.build_stable_text()
    a = client.post("/api/prompt/layers", json={"quickset": "raw"}).get_json()
    assert a["active_quickset"] == "raw" and a["cache"]["prefix"] == "changed"
    assert len(m.build_stable_text()) < len(before) and "# Soul" not in m.build_stable_text()
    assert a["totals"]["stable_chars"] == len(m.build_stable_text())
    a = client.post("/api/prompt/layers", json={"included": {"soul": True}}).get_json()
    assert a["active_quickset"] == "persona"
    assert client.post("/api/prompt/layers", json={"included": {"constitution": False}}).status_code == 400
    assert client.post("/api/prompt/layers", json={"quickset": "nope"}).status_code == 404
    assert client.post("/api/prompt/layers", json={}).status_code == 400


def test_a_body_without_a_real_memory_manager_says_so_instead_of_guessing():
    from unittest.mock import MagicMock
    from tower.app import create_tower
    root, _ = make_body()
    agent = MagicMock()
    agent.memory.config_dir, agent.memory.memory_dir = str(root / "config"), str(root / "memory")
    agent._running_turns = set()
    client = create_tower(agent=agent, scheduler=None).test_client()
    assert client.get("/api/prompt/anatomy").status_code == 503
