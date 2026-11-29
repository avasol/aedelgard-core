"""SPEC_drone.md slice 5: flags, /model fields, /supreme names its brain, the web card."""
from pathlib import Path

from harness import commands as cm
from harness.catalogue_flags import flags

ROOT = Path(__file__).resolve().parent.parent


def test_flags_text_model_with_tools():
    row = {"modality": {"output": ["text"]}, "features": ["tool_use", "vision"]}
    assert flags(row) == {"chat": True, "tools": True}


def test_flags_image_model_is_not_chat():
    row = {"modality": {"input": ["text", "image"], "output": ["image"]},
           "features": ["image_generation", "image_editing"]}
    assert flags(row)["chat"] is False


def test_flags_realtime_voice_is_not_chat():
    assert flags({"features": ["voice", "realtime", "audio"]})["chat"] is False


def test_flags_unknown_is_kept():
    assert flags({}) == {"chat": True, "tools": True}
    assert flags({"features": []}) == {"chat": True, "tools": True}


def test_flags_known_without_tools():
    assert flags({"features": ["vision"]}) == {"chat": True, "tools": False}


CAT = [
    {"id": "a1", "provider": "anthropic", "label": "A One", "tier": "flagship", "status": "active", "price": "$5/1M"},
    {"id": "a2", "provider": "anthropic", "label": "A Two", "tier": "fast", "status": "active", "price": "$1/1M"},
    {"id": "img", "provider": "anthropic", "label": "Img", "tier": "fast", "status": "active", "chat": False},
    {"id": "nt", "provider": "anthropic", "label": "No Tools", "tier": "micro", "status": "active", "tools": False},
]


class Ctx:
    def __init__(self, ranked=None):
        self._ranked = ranked if ranked is not None else [{"provider": "anthropic", "model_id": "a1"}]
        self.recommend_calls = []
    def held_providers(self): return ["anthropic"]
    def catalogue(self): return list(CAT)
    def current_model(self): return ("anthropic", "a2")
    def recommend(self, task, providers, budget_per_1m=None):
        self.recommend_calls.append((task, list(providers), budget_per_1m))
        return list(self._ranked)


def test_model_provider_option_marks_current():
    r = cm.run("model", "", Ctx())
    assert r["options"][0]["current"] is True
    assert r["options"][0]["label"] == "anthropic (3 models)"   # image row not counted


def test_model_rows_carry_fields_and_drop_non_chat():
    r = cm.run("model", "anthropic", Ctx())
    labels = [o["label"] for o in r["options"]]
    assert "Img" not in labels and "No Tools" in labels          # /model keeps tool-less chat
    a2 = next(o for o in r["options"] if o["label"] == "A Two")
    assert a2["tier"] == "fast" and a2["price"] == "$1/1M" and a2["current"] is True
    a1 = next(o for o in r["options"] if o["label"] == "A One")
    assert not a1.get("current")


def test_supreme_without_task_names_the_brain():
    ctx = Ctx()
    r = cm.run("supreme", "", ctx)
    assert r["kind"] == "text"
    assert "A One (anthropic)" in r["text"] and "Aedelsten's best" in r["text"]
    assert "/supreme <task>" in r["text"]
    assert ctx.recommend_calls and ctx.recommend_calls[0][0] == "reasoning"
    assert ctx.recommend_calls[0][2] is None


def test_supreme_without_task_and_no_ranking():
    r = cm.run("supreme", "", Ctx(ranked=[]))
    assert "/supreme" in r["text"] and "could not rank" in r["text"]


def test_web_card_classes_and_no_glued_hint():
    src = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
    for cls in (".cmd-choice", ".cmd-q", ".cmd-opt", ".cmd-name", ".cmd-tier",
                ".cmd-badge", ".cmd-price", ".cmd-opt.current", ".cmd-opt.more", ".cmd-opt.chosen"):
        assert cls + "{" in src or cls + " {" in src or cls + "," in src, cls
    i = src.index("function runCommand(")
    body = src[i:src.index("function sendMsg(", i)]
    for name in ("cmd-choice", "cmd-opt", "cmd-badge", "cmd-price", "badges", "chosen"):
        assert name in body, name
    assert "btn.textContent=o.label" not in body
