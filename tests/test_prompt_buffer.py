"""THE HELD THOUGHT: prompts written while a turn runs are held, not sent.

The harness, not the page and not the model, decides that a turn has ended: a
held prompt opens only once its turn has left the agent's running set."""
from __future__ import annotations

import json

import pytest
from flask import Flask

from harness import prompt_buffer as pb
from tower.buffer_routes import register_buffer


class FakeAgent:
    """The two maps Agent.respond keeps: running turns and their channels."""

    def __init__(self):
        self._running_turns: set[str] = set()
        self._running_channels: dict[str, str] = {}

    def start(self, turn_id, channel="tower"):
        self._running_turns.add(turn_id)
        self._running_channels[turn_id] = channel

    def end(self, turn_id):
        self._running_turns.discard(turn_id)
        self._running_channels.pop(turn_id, None)


@pytest.fixture
def client(tmp_path):
    agent = FakeAgent()
    app = Flask(__name__)
    register_buffer(app, agent, tmp_path)
    return app.test_client(), agent, tmp_path


def test_hold_stamps_sha_turn_and_time_in_written_order(tmp_path):
    buf = pb.PromptBuffer(tmp_path / "b.json")
    a = buf.hold("first thought", "turn-a", now=1000.0)
    b = buf.hold("second thought", "turn-a", now=1001.0)
    assert len(a["sha"]) == 64 and a["sha"] != b["sha"]
    assert a["turn_id"] == "turn-a" and a["ts"] == 1000.0
    assert [i["text"] for i in buf.items()] == ["first thought", "second thought"]
    assert [i["position"] for i in buf.items()] == [1, 2]


def test_a_held_prompt_is_sealed_until_the_harness_ends_its_turn(tmp_path):
    agent = FakeAgent()
    agent.start("t1")
    buf = pb.PromptBuffer(tmp_path / "b.json")
    sha = buf.hold("wait for me", pb.running_turn(agent))["sha"]
    assert buf.items(agent)[0]["ready"] is False
    with pytest.raises(pb.HoldRefused):
        buf.take([sha], agent)
    assert len(buf.items(agent)) == 1            # a refused take removes nothing
    agent.end("t1")
    assert buf.items(agent)[0]["ready"] is True
    assert [t["text"] for t in buf.take([sha], agent)] == ["wait for me"]
    assert buf.items(agent) == []


def test_only_the_tower_turn_binds_a_held_prompt():
    agent = FakeAgent()
    agent.start("steward-1", channel="steward")
    assert pb.running_turn(agent) is None
    agent.start("t2")
    assert pb.running_turn(agent) == "t2"


def test_the_buffer_survives_a_restart(tmp_path):
    path = tmp_path / "memory" / "prompt_buffer.json"
    pb.PromptBuffer(path).hold("keep me", "t1")
    again = pb.PromptBuffer(path)
    assert [i["text"] for i in again.items()] == ["keep me"]


def test_empty_oversized_and_overfull_are_refused(tmp_path):
    buf = pb.PromptBuffer(tmp_path / "b.json")
    with pytest.raises(pb.HoldRefused):
        buf.hold("   ", None)
    with pytest.raises(pb.HoldRefused):
        buf.hold("x" * (pb.MAX_CHARS + 1), None)
    for n in range(pb.MAX_HELD):
        buf.hold(f"p{n}", None)
    with pytest.raises(pb.HoldRefused):
        buf.hold("one too many", None)


def test_compose_tells_the_mind_the_text_predates_the_result():
    held = [{"sha": "a" * 64, "text": "check the tests", "turn_id": "9f2c41ab77", "ts": 0.0},
            {"sha": "b" * 64, "text": "and the docs", "turn_id": "9f2c41ab77", "ts": 60.0}]
    msg = pb.compose(held, "now ship it")
    assert msg.startswith("[Harness · prompt buffer]")
    assert "before they saw its result" in msg
    # held first, in the order written; the current prompt last
    assert msg.index("check the tests") < msg.index("and the docs") < msg.index("now ship it")
    assert "sha aaaaaaaaaaaa" in msg and "during turn 9f2c41ab" in msg and "00:01:00 UTC" in msg
    assert "Current prompt (written after the result)" in msg
    carry = pb.compose(held[:1])
    assert "Current prompt" not in carry and "check the tests" in carry
    with pytest.raises(pb.HoldRefused):
        pb.compose([])


def test_preview_shortens_and_folds():
    long = "word " * 80
    buf = pb.PromptBuffer(None)
    buf.hold(long, None)
    buf.hold("line one\nline two", None)
    buf.hold("short", None)
    a, b, c = buf.items()
    assert a["folded"] and len(a["preview"]) <= pb.PREVIEW_CHARS and a["preview"].endswith("…")
    assert b["folded"] and b["preview"].startswith("line one")
    assert not c["folded"] and c["preview"] == "short"


def test_buffered_text_never_touches_the_stable_prefix():
    """Held text reaches the mind only as a user message composed here; the
    module has no path into the system prompt or the memory layers."""
    import inspect
    src = inspect.getsource(pb)
    for name in ("memory", "_stable_parts", "system_prompt", "root_line", "providers"):
        assert f"import {name}" not in src and f"from harness.{name}" not in src


def test_routes_hold_against_the_running_turn_and_open_at_its_end(client):
    c, agent, root = client
    agent.start("t9")
    r = c.post("/api/chat/buffer", json={"text": "a later thought"})
    assert r.status_code == 200
    d = r.get_json()
    assert d["turn"] == {"running": True, "turn_id": "t9"}
    sha = d["held"][0]["sha"]
    assert d["held"][0]["turn_id"] == "t9" and d["held"][0]["ready"] is False
    assert (root / "memory" / "prompt_buffer.json").exists()

    r = c.post("/api/chat/buffer/compose", json={"shas": [sha], "message": ""})
    assert r.status_code == 409                   # sealed while its turn runs
    agent.end("t9")
    d = c.get("/api/chat/buffer").get_json()
    assert d["turn"]["running"] is False and d["held"][0]["ready"] is True

    r = c.post("/api/chat/buffer/compose", json={"shas": [sha], "message": "and this"})
    assert r.status_code == 200
    d = r.get_json()
    assert "a later thought" in d["message"] and d["message"].rstrip().endswith("and this")
    assert d["sent"] == [sha] and d["held"] == []
    assert c.post("/api/chat/buffer/compose", json={"shas": [sha]}).status_code == 409


def test_routes_discard_one_and_all(client):
    c, agent, _ = client
    s1 = c.post("/api/chat/buffer", json={"text": "one"}).get_json()["held"][0]["sha"]
    c.post("/api/chat/buffer", json={"text": "two"})
    c.post("/api/chat/buffer", json={"text": "three"})
    d = c.post("/api/chat/buffer/discard", json={"sha": s1}).get_json()
    assert [h["text"] for h in d["held"]] == ["two", "three"]
    assert c.post("/api/chat/buffer/discard", json={"sha": s1}).status_code == 404
    assert c.post("/api/chat/buffer/discard", json={"all": True}).get_json()["held"] == []


def test_holding_with_no_turn_running_is_ready_at_once(client):
    c, agent, _ = client
    d = c.post("/api/chat/buffer", json={"text": "between turns"}).get_json()
    assert d["held"][0]["turn_id"] is None and d["held"][0]["ready"] is True
    assert c.post("/api/chat/buffer", json={"text": ""}).status_code == 400
    assert json.loads(c.post("/api/chat/buffer/compose", json={"shas": "x"}).data)["error"]


SHOT = "data:image/png;base64,iVBORw0KGgo="


def test_a_screenshot_is_held_with_its_prompt_and_comes_back_on_send(client):
    c, agent, root = client
    agent.start("t1")
    d = c.post("/api/chat/buffer", json={"text": "check this", "images": [SHOT]}).get_json()
    held = d["held"][0]
    assert held["image_count"] == 1 and "images" not in held          # the polled state carries no bytes
    assert SHOT in (root / "memory" / "prompt_buffer.json").read_text()  # a restart keeps it
    only = c.post("/api/chat/buffer", json={"text": "", "images": [SHOT, SHOT]}).get_json()["held"][1]
    assert only["image_count"] == 2 and only["text"] == ""            # a screenshot alone can be held
    agent.end("t1")
    d = c.post("/api/chat/buffer/compose", json={"shas": [held["sha"], only["sha"]], "message": ""}).get_json()
    assert d["images"] == [SHOT, SHOT, SHOT]                          # in the order written
    assert "1 image attached" in d["message"] and "2 images attached" in d["message"]
    assert "(an image, no text)" in d["message"]


def test_images_are_part_of_the_sha_and_bad_ones_are_refused(tmp_path):
    buf = pb.PromptBuffer(tmp_path / "b.json")
    a = buf.hold("same", "t", now=1.0)
    b = buf.hold("same", "t", now=1.0, images=[SHOT])
    assert a["sha"] != b["sha"]
    assert a["sha"] == pb._sha("same", "t", 1.0)                      # text-only shas unchanged
    for bad in (["https://x/y.png"], [SHOT] * 6, "data:image/png;base64,x", ["data:image/png;base64," + "A" * pb.MAX_IMAGE_CHARS]):
        with pytest.raises(pb.HoldRefused):
            buf.hold("x", "t", images=bad)
    with pytest.raises(pb.HoldRefused):
        buf.hold("", "t", images=[])


def test_a_send_over_the_image_cap_is_refused_before_the_tray_lets_go(client):
    """The chat refuses more than MAX_IMAGES per message. Two held prompts with
    three screenshots each, or held ones plus the composer's own, must be refused
    BEFORE take() removes them, or the refused send loses them from the tray."""
    c, agent, _ = client
    a = c.post("/api/chat/buffer", json={"text": "a", "images": [SHOT] * 3}).get_json()["held"][0]
    b = c.post("/api/chat/buffer", json={"text": "b", "images": [SHOT] * 3}).get_json()["held"][1]
    r = c.post("/api/chat/buffer/compose", json={"shas": [a["sha"], b["sha"]], "message": ""})
    assert r.status_code == 409 and "image" in r.get_json()["error"]
    r = c.post("/api/chat/buffer/compose", json={"shas": [a["sha"]], "message": "x", "attached": 3})
    assert r.status_code == 409
    assert len(c.get("/api/chat/buffer").get_json()["held"]) == 2       # nothing was taken
    d = c.post("/api/chat/buffer/compose", json={"shas": [a["sha"]], "message": "x", "attached": 2}).get_json()
    assert len(d["images"]) == 3                                        # 3 held + 2 composer = 5 fits


def test_a_screenshot_added_after_holding_joins_the_held_prompt(client):
    """The operator held "I forgot to add the screenshot" and the image stayed in the
    composer. Attach moves it onto the held prompt; the sha keeps the stamp of
    the thought as written, and the mind is told the image came later."""
    c, agent, root = client
    agent.start("t1")
    held = c.post("/api/chat/buffer", json={"text": "I forgot to add the screenshot"}).get_json()["held"][0]
    d = c.post("/api/chat/buffer/attach", json={"sha": held["sha"], "images": [SHOT]}).get_json()
    after = d["held"][0]
    assert after["sha"] == held["sha"] and after["image_count"] == 1 and after["late_images"] == 1
    assert "images" not in after and not after["ready"]                 # still sealed, still no bytes polled
    assert SHOT in (root / "memory" / "prompt_buffer.json").read_text()
    r = c.post("/api/chat/buffer/attach", json={"sha": held["sha"], "images": [SHOT] * 5})
    assert r.status_code == 409 and "at most 5" in r.get_json()["error"]
    assert c.post("/api/chat/buffer/attach", json={"sha": "nope", "images": [SHOT]}).status_code == 409
    assert c.post("/api/chat/buffer/attach", json={"sha": held["sha"], "images": []}).status_code == 409
    assert c.get("/api/chat/buffer").get_json()["held"][0]["image_count"] == 1   # refusals changed nothing
    agent.end("t1")
    d = c.post("/api/chat/buffer/compose", json={"shas": [held["sha"]], "message": ""}).get_json()
    assert d["images"] == [SHOT]
    assert "1 image attached (1 added at" in d["message"] and "after it was held" in d["message"]


def test_compose_says_nothing_about_late_images_when_none_came_late(tmp_path):
    buf = pb.PromptBuffer(tmp_path / "b.json")
    item = buf.hold("x", "t", now=1.0, images=[SHOT])
    assert "after it was held" not in pb.compose([buf.take([item["sha"]])[0]])
