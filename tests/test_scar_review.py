"""THE REVIEW QUEUE (harness/scar_review.py): what waits on the person, why, and
what the body suggests. A verdict is kept, so a judged scar stays quiet until
something about it changes."""
from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from harness import graft, scar_review as sr, scars

TODAY = date(2026, 12, 26)
LINES = ("- [S003 | promoted 2026-09-02 | corridor: release] Before a release -> run the gate.\n"
         "- [S007 | promoted 2026-12-15] Before git push -> check for private names.\n")


@pytest.fixture
def body(tmp_path, monkeypatch):
    for d in ("config", "memory", "skills"):
        (tmp_path / d).mkdir()
    (tmp_path / "config" / "SCARS.md").write_text(f"{scars.BEGIN}\n{LINES}{scars.END}\n", encoding="utf-8")
    monkeypatch.setenv("AEDELGARD_SCARS_FILE", str(tmp_path / "config" / "SCARS.md"))
    monkeypatch.setenv("AEDELGARD_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("AEDELGARD_SKILLS_DIR", str(tmp_path / "skills"))
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("MEMPALACE_PATH", str(tmp_path / "no-palace"))
    monkeypatch.setattr(graft, "_gather_evidence", lambda text: [])
    return tmp_path


def _corrections(root, **after):
    (root / "memory" / "scar_corrections.json").write_text(json.dumps(
        {"as_of": "2026-12-25", "scars": {k: {"before": 3, "after": n} for k, n in after.items()}}), encoding="utf-8")


def _predicate(root, sid):
    (root / "config" / "scar_predicates.json").write_text(json.dumps(
        {"predicates": [{"scar_id": sid, "command_regex": "x", "check_cmd": ["x"]}]}), encoding="utf-8")


def _fires(root, sid, n, day=TODAY):
    d = root / "memory" / "adjudicator"
    d.mkdir(exist_ok=True)
    row = json.dumps({"ts": f"{day}T10:00:00+00:00", "kind": "scar_predicate", "scar_id": sid, "denied": True})
    (d / f"{day}.jsonl").write_text((row + "\n") * n, encoding="utf-8")


def _draft(sid):
    assert graft.graft(sid, _draft_fn=lambda s, u: "# Skill: x (GRAFT DRAFT)\n").startswith("Grafted")


def _q(root, today=TODAY):
    return {i["scar_id"]: i for i in sr.queue(root, today=today)["items"]}


def _text(sid):
    return next(s["text"] for s in scars.list_scars() if s["id"] == sid)


def _judge(root, sid, decision, today=TODAY):
    return sr.record(root, sid, decision, _text(sid), by="the human", today=today)


def test_a_scar_nobody_judged_waits_and_a_kept_one_does_not(body):
    assert {k: v["kind"] for k, v in _q(body).items()} == {"S003": "new", "S007": "new"}
    assert _q(body)["S003"]["remedy"]["do"] == "keep"
    assert _judge(body, "S003", "keep")["ok"]
    assert set(_q(body)) == {"S007"}
    log = "".join(p.read_text(encoding="utf-8") for p in (body / "memory").glob("*.md"))
    assert "SCAR REVIEWED [S003]: keep by the human" in log


def test_a_clean_or_missing_tissue_asks_nothing(body):
    (body / "config" / "SCARS.md").unlink()
    assert sr.queue(body) == {"count": 0, "items": []}


def test_a_mistake_that_came_back_is_prescribed_a_check_then_a_sharper_rule(body):
    _corrections(body, S007=2)
    item = _q(body)["S007"]
    assert (item["kind"], item["remedy"]["do"]) == ("returning", "check")
    assert "came back" in item["evidence"] and "draft" in item["choices"]
    _predicate(body, "S007")
    item = _q(body)["S007"]
    assert item["remedy"]["do"] == "sharpen" and "check" not in item["choices"]


def test_a_kept_scar_returns_only_when_more_corrections_come(body):
    _corrections(body, S007=2)
    _judge(body, "S007", "keep")
    assert "S007" not in _q(body)
    _corrections(body, S007=3)
    assert _q(body)["S007"]["kind"] == "returning"


def test_a_check_that_keeps_firing_is_prescribed_a_skill(body):
    _predicate(body, "S007")
    _fires(body, "S007", 5)
    item = _q(body)["S007"]
    assert (item["kind"], item["remedy"]["do"]) == ("firing", "draft")


def test_a_check_that_caught_nothing_for_90_days_is_offered_for_retirement(body):
    _predicate(body, "S003")
    item = _q(body)["S003"]
    assert (item["kind"], item["remedy"]["do"]) == ("idle", "retire")
    _judge(body, "S003", "keep")
    assert "S003" not in _q(body, TODAY + timedelta(days=89))
    assert _q(body, TODAY + timedelta(days=90))["S003"]["kind"] == "idle"


def test_an_amended_scar_is_judged_again_with_its_old_words(body):
    old = _text("S007")
    _judge(body, "S007", "keep")
    scars.amend("S007", "Before git push -> run the name check.")
    item = _q(body)["S007"]
    assert item["kind"] == "amended" and item["was"] == old


@pytest.mark.parametrize("asked", ["retire", "check", "sharpen"])
def test_what_the_mind_was_asked_rests_then_returns_if_nothing_happened(body, asked):
    _judge(body, "S003", asked)
    assert "S003" not in _q(body, TODAY + timedelta(days=13))
    item = _q(body, TODAY + timedelta(days=14))["S003"]
    assert item["kind"] == "asked" and item["remedy"]["do"] == asked


def test_a_check_that_was_asked_for_and_attached_is_settled(body):
    _judge(body, "S007", "check")
    _predicate(body, "S007")
    assert "S007" not in _q(body, TODAY + timedelta(days=30))


def test_a_draft_is_read_before_its_scar_and_once(body):
    _draft("S007")
    items = sr.queue(body, today=TODAY)["items"]
    assert [(i["kind"], i["scar_id"]) for i in items] == [("draft", "S007"), ("new", "S003")]
    assert items[0]["draft"]["slug"].startswith("DRAFT_") and items[0]["choices"] == ["bless", "dismiss"]


def test_an_orphan_draft_can_only_be_dismissed(body):
    _draft("S007")
    scars.retire("S007", "done")
    item = _q(body)["S007"]
    assert item["kind"] == "orphan" and item["choices"] == ["dismiss"]


def test_a_blessed_skill_leaves_no_draft_to_offer(body):
    _draft("S007")
    graft.bless(graft.list_drafts()[0]["slug"])
    assert "draft" not in _q(body)["S007"]["choices"]


def test_a_verdict_on_words_that_changed_is_refused(body):
    out = sr.record(body, "S007", "keep", "something else", by="the human")
    assert not out["ok"] and "changed" in out["error"]
    assert not sr.record(body, "S099", "keep", "x", by="the human")["ok"]
    assert not sr.record(body, "S007", "burn", _text("S007"), by="the human")["ok"]
    assert not (body / "memory" / "scar_reviews.json").exists()


def test_a_broken_record_file_asks_again_and_never_raises(body):
    (body / "memory" / "scar_reviews.json").write_text('{"S003": 4, "S007": {"at": []}}', encoding="utf-8")
    assert set(_q(body)) == {"S003", "S007"}
    (body / "memory" / "scar_reviews.json").write_text("{nope", encoding="utf-8")
    assert set(_q(body)) == {"S003", "S007"}


# ── the routes ───────────────────────────────────────────────────────


@pytest.fixture
def web(body):
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    client = app.test_client()
    client.token = {"X-Aedelgard-Approval-Token": app.config["APPROVAL_TOKEN"]}
    return client


def test_the_queue_is_served_and_a_verdict_is_the_persons(web, body):
    assert web.get("/api/scars/review").get_json()["count"] == 2
    verdict = {"id": "S003", "decision": "keep", "text": _text("S003")}
    assert web.post("/api/scars/review", json=verdict).status_code == 403
    assert web.get("/api/scars/review").get_json()["count"] == 2
    assert web.post("/api/scars/review", json=verdict, headers=web.token).get_json()["count"] == 1
    assert web.post("/api/scars/review", json=dict(verdict, text="old"), headers=web.token).status_code == 409


def test_a_skill_is_drafted_only_on_the_persons_word_and_once(web, body, monkeypatch):
    asked = []

    async def naked(system, user):
        asked.append(user)
        return "# Skill: names (GRAFT DRAFT)\n"
    monkeypatch.setattr(graft, "_draft", naked)
    assert web.post("/api/scars/draft", json={"id": "S007"}).status_code == 403 and asked == []
    done = web.post("/api/scars/draft", json={"id": "S007"}, headers=web.token)
    assert done.status_code == 200 and done.get_json()["slug"].startswith("DRAFT_")
    assert web.post("/api/scars/draft", json={"id": "S007"}, headers=web.token).status_code == 409
    assert len(asked) == 1
    assert web.post("/api/scars/draft", json={"id": "S099"}, headers=web.token).status_code == 404


def test_a_draft_that_cannot_be_written_says_why(web, monkeypatch):
    async def no_key(system, user):
        raise RuntimeError("NebiusProvider needs NEBIUS_API_KEY.")
    monkeypatch.setattr(graft, "_draft", no_key)
    res = web.post("/api/scars/draft", json={"id": "S007"}, headers=web.token)
    assert res.status_code == 502 and "NEBIUS_API_KEY" in res.get_json()["error"]


def test_blessing_a_skill_judges_its_scar_too(web, body):
    _draft("S007")
    slug = graft.list_drafts()[0]["slug"]
    assert web.post("/api/scars/bless", json={"slug": slug}, headers=web.token).status_code == 200
    assert set(_q(body)) == {"S003"}


def test_dismissing_a_draft_leaves_its_scar_to_judge(web, body):
    _draft("S007")
    slug = graft.list_drafts()[0]["slug"]
    assert web.post("/api/scars/dismiss", json={"slug": slug}, headers=web.token).status_code == 200
    assert _q(body)["S007"]["kind"] == "new"
