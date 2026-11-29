"""docs/SPEC_tips.md — one thing worth knowing, once in a while.

A body has more in it than a new person finds by looking: things they know from
other tools or subscriptions under another name, and things a key they hold (or
lack) decides. `harness/tips.py` picks at most one tip every few days from the
catalogue that ships in the Mind (`tower/tips.json`), fitted to the keys the
person holds, never the same one twice, and quiet when asked to be.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from harness import keyring as kr
from harness import local_keyring as lk
from harness import tips

ROOT = Path(__file__).resolve().parent.parent
DAY = 86400
T0 = 1_800_000_000.0

A = {"id": "a", "title": "A", "text": "a."}
B = {"id": "b", "title": "B", "text": "b.", "when": {"has_any": ["openai", "gemini"]}}
C = {"id": "c", "title": "C", "text": "c.", "when": {"has_none": ["aedk"]}}


def _cat(tmp_path, items):
    p = tmp_path / "tips.json"
    p.write_text(json.dumps({"format": 1, "tips": items}), encoding="utf-8")
    return p


def _next(root, facts=(), now=T0, cat=None, env=None):
    return tips.next_tip(root, set(facts), now=now, catalogue=cat, env=env or {})


# ── the shipped catalogue ────────────────────────────────────────────────────

def test_the_shipped_catalogue_is_well_formed():
    items = tips.load_catalogue()
    assert len(items) >= 8
    ids = [t["id"] for t in items]
    assert len(ids) == len(set(ids))
    chat = (ROOT / "tower/templates/chat.html").read_text(encoding="utf-8")
    for t in items:
        assert re.fullmatch(r"[a-z][a-z0-9-]{1,40}", t["id"]), t["id"]
        assert t["title"].strip() and t["text"].strip()
        assert len(t["title"]) <= 60 and len(t["text"]) <= 280, t["id"]
        assert set(t) <= {"id", "title", "text", "known_as", "command", "go", "when"}, t["id"]
        go = t.get("go")
        if go:
            assert set(go) <= {"label", "click", "href", "type"} and go.get("label"), t["id"]
            assert len({"click", "href", "type"} & set(go)) == 1, t["id"]
            if "click" in go:      # an item of the gear menu, by its id on the chat page
                assert re.fullmatch(r"asp[A-Za-z]+", go["click"]) and f'id="{go["click"]}"' in chat, t["id"]
            elif "type" in go:     # the command this tip teaches, put in the message box
                assert go["type"] == "/" + t["command"], t["id"]
            else:                  # a same-origin page
                assert go["href"].startswith("/") and not go["href"].startswith("//"), t["id"]
        when = t.get("when") or {}
        assert set(when) <= {"has_any", "has_none"}, t["id"]
        for slots in when.values():
            assert isinstance(slots, list) and slots and all(isinstance(s, str) for s in slots), t["id"]


def test_every_slash_command_is_taught_or_deliberately_left_out():
    """The tips are the curriculum: a command cannot ship without a tip that
    teaches it, unless it stands in NOT_TAUGHT with the reason."""
    from harness import commands
    registered = {c.name for c in commands.registry()}
    taught = [t["command"] for t in tips.load_catalogue() if t.get("command")]
    assert len(taught) == len(set(taught)), "one tip per command"
    assert set(taught) <= registered, f"tips teach unknown commands: {set(taught) - registered}"
    assert set(tips.NOT_TAUGHT) <= registered and not (set(tips.NOT_TAUGHT) & set(taught))
    assert all(reason.strip() for reason in tips.NOT_TAUGHT.values())
    missing = registered - set(taught) - set(tips.NOT_TAUGHT)
    assert not missing, f"no tip teaches: {sorted('/' + m for m in missing)}"
    for t in tips.load_catalogue():
        if t.get("command"):
            assert "/" + t["command"] in t["text"], f"{t['id']} never names its command"
            assert (t.get("go") or {}).get("type") == "/" + t["command"], t["id"]


def test_no_tip_borrows_another_products_mascot():
    blob = json.dumps(tips.load_catalogue()).lower() + (ROOT / "tower/static/signal-tips.js").read_text(encoding="utf-8").lower()
    for word in ("clippy", "paperclip", "paper clip"):
        assert word not in blob


def test_a_missing_or_broken_catalogue_is_no_tips(tmp_path):
    assert tips.load_catalogue(tmp_path / "missing.json") == []
    (tmp_path / "bad.json").write_text("{torn", encoding="utf-8")
    assert tips.load_catalogue(tmp_path / "bad.json") == []


# ── once in a while ──────────────────────────────────────────────────────────

def test_a_new_body_is_left_alone_for_the_first_day(tmp_path):
    cat = _cat(tmp_path, [A])
    assert _next(tmp_path, now=T0, cat=cat) is None                 # the clock starts here
    assert _next(tmp_path, now=T0 + DAY - 60, cat=cat) is None
    assert _next(tmp_path, now=T0 + DAY + 60, cat=cat)["id"] == "a"


def test_an_unanswered_tip_stays_the_same_one(tmp_path):
    cat = _cat(tmp_path, [A, {"id": "z", "title": "Z", "text": "z."}])
    _next(tmp_path, now=T0, cat=cat)
    assert _next(tmp_path, now=T0 + 2 * DAY, cat=cat)["id"] == "a"
    assert _next(tmp_path, now=T0 + 9 * DAY, cat=cat)["id"] == "a"


def test_after_a_tip_is_seen_the_next_waits_a_few_days_and_none_repeats(tmp_path):
    cat = _cat(tmp_path, [A, {"id": "z", "title": "Z", "text": "z."}])
    _next(tmp_path, now=T0, cat=cat)
    seen_at = T0 + 2 * DAY
    assert tips.mark_seen(tmp_path, "a", now=seen_at, catalogue=cat) is True
    assert _next(tmp_path, now=seen_at + tips.EVERY_S - 60, cat=cat) is None
    assert _next(tmp_path, now=seen_at + tips.EVERY_S + 60, cat=cat)["id"] == "z"
    tips.mark_seen(tmp_path, "z", now=seen_at + tips.EVERY_S + 120, catalogue=cat)
    assert _next(tmp_path, now=seen_at + 400 * DAY, cat=cat) is None    # all seen: quiet until new tips ship


def test_asking_for_another_skips_the_wait_but_not_a_pause_or_the_off_switch(tmp_path):
    cat = _cat(tmp_path, [A, {"id": "z", "title": "Z", "text": "z."}])
    _next(tmp_path, now=T0, cat=cat)
    seen_at = T0 + 2 * DAY
    tips.mark_seen(tmp_path, "a", now=seen_at, catalogue=cat)
    assert _next(tmp_path, now=seen_at + 60, cat=cat) is None
    assert tips.next_tip(tmp_path, set(), now=seen_at + 60, catalogue=cat, env={}, eager=True)["id"] == "z"
    assert tips.next_tip(tmp_path, set(), now=seen_at + 60, catalogue=cat,
                         env={"AEDELGARD_TIPS": "0"}, eager=True) is None
    tips.pause(tmp_path, now=seen_at + 60)
    assert tips.next_tip(tmp_path, set(), now=seen_at + 120, catalogue=cat, env={}, eager=True) is None


def test_tips_fit_the_keys_the_person_holds(tmp_path):
    cat = _cat(tmp_path, [B, C])
    _next(tmp_path, now=T0, cat=cat)
    later = T0 + 2 * DAY
    assert _next(tmp_path, {"anthropic", "aedk"}, now=later, cat=cat) is None
    assert _next(tmp_path, {"gemini", "aedk"}, now=later, cat=cat)["id"] == "b"
    assert _next(tmp_path, {"anthropic"}, now=later, cat=cat)["id"] == "c"


def test_pause_keeps_tips_away_for_a_month(tmp_path):
    cat = _cat(tmp_path, [A])
    _next(tmp_path, now=T0, cat=cat)
    paused_at = T0 + 2 * DAY
    tips.pause(tmp_path, now=paused_at)
    assert _next(tmp_path, now=paused_at + tips.PAUSE_S - 60, cat=cat) is None
    assert _next(tmp_path, now=paused_at + tips.PAUSE_S + 60, cat=cat)["id"] == "a"


def test_the_environment_can_switch_tips_off(tmp_path):
    cat = _cat(tmp_path, [A])
    _next(tmp_path, now=T0, cat=cat)
    assert _next(tmp_path, now=T0 + 2 * DAY, cat=cat, env={"AEDELGARD_TIPS": "0"}) is None
    assert _next(tmp_path, now=T0 + 2 * DAY, cat=cat, env={"AEDELGARD_TIPS": "1"})["id"] == "a"


def test_an_unreadable_state_file_means_quiet_and_is_not_overwritten(tmp_path):
    cat = _cat(tmp_path, [A])
    (tmp_path / "config").mkdir()
    state = tmp_path / "config" / "tips_state.json"
    state.write_text("{torn", encoding="utf-8")
    assert _next(tmp_path, now=T0 + 9 * DAY, cat=cat) is None
    assert tips.mark_seen(tmp_path, "a", now=T0, catalogue=cat) is False
    assert state.read_text(encoding="utf-8") == "{torn"


def test_marking_an_unknown_tip_changes_nothing(tmp_path):
    cat = _cat(tmp_path, [A])
    _next(tmp_path, now=T0, cat=cat)
    assert tips.mark_seen(tmp_path, "../../etc", now=T0 + DAY, catalogue=cat) is False
    assert _next(tmp_path, now=T0 + 2 * DAY, cat=cat)["id"] == "a"


# ── the routes ───────────────────────────────────────────────────────────────

@pytest.fixture
def body(tmp_path, monkeypatch):
    from tower.app import create_tower
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.delenv("AEDELGARD_TIPS", raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AGENT_PROVIDER", "openai")
    (tmp_path / "consent.json").write_text(json.dumps({"accepted": True}))
    lk.save(tmp_path / ".env", {"openai": {"key": "sk-synthetic-openai-0001"}, "_active": "openai"})
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client(), tmp_path


def test_the_body_offers_a_tip_takes_seen_and_pause(body, monkeypatch):
    client, root = body
    clock = {"now": T0}
    monkeypatch.setattr(tips.time, "time", lambda: clock["now"])

    assert client.get("/api/tips/next").get_json() == {"tip": None}          # day one: quiet
    clock["now"] = T0 + 2 * DAY
    tip = client.get("/api/tips/next").get_json()["tip"]
    assert tip and tip["title"] and tip["text"]
    held_only = [t["id"] for t in tips.load_catalogue() if "openai" in (t.get("when") or {}).get("has_none", [])]
    assert tip["id"] not in held_only                                        # fitted to the held OpenAI key

    assert client.post(f"/api/tips/{tip['id']}/seen").status_code == 200
    assert client.get("/api/tips/next").get_json() == {"tip": None}          # the next one waits
    another = client.get("/api/tips/next?more=1").get_json()["tip"]          # ...unless asked for
    assert another and another["id"] != tip["id"]
    assert client.post("/api/tips/no-such-tip/seen").status_code == 404

    clock["now"] = T0 + 2 * DAY + tips.EVERY_S + 60
    second = client.get("/api/tips/next").get_json()["tip"]
    assert second and second["id"] != tip["id"]
    assert client.post("/api/tips/pause").status_code == 200
    assert client.get("/api/tips/next").get_json() == {"tip": None}


# ── onboarding says what is new ──────────────────────────────────────────────

def test_setup_names_image_generation_without_a_vendor_and_says_where_the_order_is_set():
    html = (ROOT / "tower/templates/setup.html").read_text(encoding="utf-8")
    line = next(l for l in html.splitlines() if l.strip().startswith("image_gen:"))
    assert "DALL" not in line
    assert "Keys & Repos" in line and "Image generation" in line


def test_setup_says_there_is_more_to_find_later():
    html = (ROOT / "tower/templates/setup.html").read_text(encoding="utf-8")
    assert 'id="moreToFind"' in html
    block = html[html.index('id="moreToFind"'):][:500]
    assert "every few days" in block
