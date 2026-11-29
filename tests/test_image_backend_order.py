"""Image generation: Aedelsten says which held keys can make images; the person orders them.

`harness/image_backends.py` reads the Aedelsten catalogue for image models,
keeps the person's order in <data>/config/image_backends.json, and hands
`generate_image` the backends to try, in order. With no catalogue and no saved
order the old rule stands: OpenAI first, Gemini first when Gemini is the brain.
"""
from __future__ import annotations

import asyncio
import base64
import json

import pytest

from harness import image_backends as ib
from harness import keyring as kr
from harness import local_keyring as lk

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
BOTH = {"OPENAI_API_KEY": "sk-test", "GEMINI_API_KEY": "g-test"}


def _catalogue(root, rows):
    (root / "aedelsten-catalogue.json").write_text(json.dumps({"models": rows}), encoding="utf-8")


def _image(provider, model="img-1"):
    return {"provider": provider, "id": model, "purpose": "image", "features": ["image_generation"]}


def _text(provider, model="chat-1"):
    return {"provider": provider, "id": model, "purpose": "text", "features": ["tool_use"]}


# ── the order generate_image tries ───────────────────────────────────────────

def test_with_nothing_saved_the_old_rule_stands(tmp_path):
    assert ib.resolve(tmp_path, BOTH) == ["openai", "gemini"]
    assert ib.resolve(tmp_path, {**BOTH, "AGENT_PROVIDER": "gemini"}) == ["gemini", "openai"]
    assert ib.resolve(tmp_path, {"GOOGLE_API_KEY": "g"}) == ["gemini"]
    assert ib.resolve(tmp_path, {}) == []


def test_the_saved_order_wins_over_the_old_rule(tmp_path):
    assert ib.save_order(tmp_path, ["gemini", "openai"]) == ["gemini", "openai"]
    assert ib.resolve(tmp_path, {**BOTH, "AGENT_PROVIDER": "openai"}) == ["gemini", "openai"]
    ib.save_order(tmp_path, ["openai", "gemini"])
    assert ib.resolve(tmp_path, {**BOTH, "AGENT_PROVIDER": "gemini"}) == ["openai", "gemini"]


def test_a_listed_backend_without_a_key_is_skipped_and_an_unlisted_one_is_appended(tmp_path):
    ib.save_order(tmp_path, ["gemini"])
    assert ib.resolve(tmp_path, {"OPENAI_API_KEY": "k"}) == ["openai"]
    assert ib.resolve(tmp_path, BOTH) == ["gemini", "openai"]


def test_aedelsten_decides_which_held_keys_can_make_images(tmp_path):
    _catalogue(tmp_path, [_image("google"), _text("openai"), _text("google")])
    assert ib.capable(tmp_path) == {"gemini"}
    assert ib.resolve(tmp_path, BOTH) == ["gemini"]


def test_a_catalogue_that_knows_no_held_image_backend_does_not_switch_images_off(tmp_path):
    _catalogue(tmp_path, [_image("nebius"), _text("openai")])
    assert ib.resolve(tmp_path, BOTH) == ["openai", "gemini"]


def test_a_catalogue_without_image_rows_or_unreadable_means_unknown(tmp_path):
    _catalogue(tmp_path, [_text("openai")])
    assert ib.capable(tmp_path) == set()
    (tmp_path / "aedelsten-catalogue.json").write_text("{torn", encoding="utf-8")
    assert ib.capable(tmp_path) == set()
    assert ib.resolve(tmp_path, BOTH) == ["openai", "gemini"]


def test_an_image_feature_alone_marks_a_model(tmp_path):
    _catalogue(tmp_path, [{"provider": "openai", "id": "x", "features": ["image_generation"]}])
    assert ib.capable(tmp_path) == {"openai"}


# ── the stored order ─────────────────────────────────────────────────────────

def test_an_unreadable_order_file_is_the_old_rule(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "image_backends.json").write_text("{torn", encoding="utf-8")
    assert ib.load_order(tmp_path) == []
    assert ib.resolve(tmp_path, BOTH) == ["openai", "gemini"]


def test_only_backends_the_body_can_call_may_be_ordered(tmp_path):
    with pytest.raises(ValueError):
        ib.save_order(tmp_path, ["nebius", "openai"])
    with pytest.raises(ValueError):
        ib.save_order(tmp_path, "openai")
    assert ib.load_order(tmp_path) == []
    assert ib.save_order(tmp_path, ["Gemini", "gemini", "openai"]) == ["gemini", "openai"]
    assert ib.load_order(tmp_path) == ["gemini", "openai"]
    assert [p.name for p in (tmp_path / "config").iterdir()] == ["image_backends.json"]


# ── generate_image follows it ────────────────────────────────────────────────

def test_generate_image_tries_the_first_backend_in_the_saved_order(tmp_path):
    from harness import image_gen
    ib.save_order(tmp_path, ["gemini", "openai"])
    calls = []

    def http(method, url, body, headers):
        calls.append(url)
        return json.dumps({"candidates": [{"content": {"parts": [
            {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(PNG).decode()}}]}}]}).encode()

    memory = tmp_path / "memory"
    memory.mkdir()
    out = asyncio.run(image_gen.generate("a lantern", memory_dir=memory, environ=dict(BOTH), _http=http))
    assert isinstance(out, list)
    assert len(calls) == 1 and "generativelanguage.googleapis.com" in calls[0]


# ── what the Keys screen is told ─────────────────────────────────────────────

def test_the_state_lists_capable_held_keys_in_order_and_flags_what_cannot_be_called(tmp_path):
    _catalogue(tmp_path, [_image("openai"), _image("gemini"), _image("nebius"), _image("mistral"),
                          _text("anthropic")])
    ib.save_order(tmp_path, ["gemini", "openai"])
    labels = {"openai": "OpenAI", "gemini": "Google", "nebius": "Nebius", "anthropic": "Anthropic"}
    st = ib.state(tmp_path, labels, {"AGENT_PROVIDER": "openai"})
    assert st["catalogue"] is True
    assert [(b["slot"], b["supported"]) for b in st["backends"]] == [
        ("gemini", True), ("openai", True), ("nebius", False)]
    assert st["backends"][0]["label"] == "Google"


def test_without_a_catalogue_the_state_lists_the_callable_held_keys(tmp_path):
    st = ib.state(tmp_path, {"openai": "OpenAI", "tavily": "Tavily"}, {})
    assert st["catalogue"] is False
    assert [(b["slot"], b["supported"]) for b in st["backends"]] == [("openai", True)]


# ── the routes ───────────────────────────────────────────────────────────────

@pytest.fixture
def body(tmp_path, monkeypatch):
    from tower.app import create_tower
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AGENT_PROVIDER", "openai")
    (tmp_path / "consent.json").write_text(json.dumps({"accepted": True}))
    lk.save(tmp_path / ".env", {"openai": {"key": "sk-synthetic-openai-0001"},
                                "gemini": {"key": "AIza-synthetic-gemini-0002"},
                                "nebius": {"key": "nb-synthetic-nebius-00003"},
                                "_active": "openai"})
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    # after boot: creating the Tower refreshes the catalogue file from Aedelsten
    _catalogue(tmp_path, [_image("openai"), _image("google"), _image("nebius")])
    return app.test_client(), tmp_path


def test_the_keychain_reports_image_backends_and_takes_a_new_order(body):
    client, root = body
    img = client.get("/api/keychain").get_json()["image_backends"]
    assert [(b["slot"], b["supported"]) for b in img["backends"]] == [
        ("openai", True), ("gemini", True), ("nebius", False)]

    r = client.post("/api/keychain/image-order", json={"order": ["gemini", "openai"]})
    assert r.status_code == 200 and r.get_json()["order"] == ["gemini", "openai"]
    assert ib.load_order(root) == ["gemini", "openai"]
    img = client.get("/api/keychain").get_json()["image_backends"]
    assert [b["slot"] for b in img["backends"]] == ["gemini", "openai", "nebius"]

    r = client.post("/api/keychain/image-order", json={"order": ["nebius"]})
    assert r.status_code == 400 and r.get_json()["error"]
    assert ib.load_order(root) == ["gemini", "openai"]


# ── the image model comes from the catalogue too ─────────────────────────────

def _openai_ok():
    return json.dumps({"data": [{"b64_json": base64.b64encode(PNG).decode()}]}).encode()


def _gemini_ok():
    return json.dumps({"candidates": [{"content": {"parts": [
        {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(PNG).decode()}}]}}]}).encode()


def _generate(root, env, responses):
    """Run generate_image against scripted HTTP; returns (result, calls)."""
    from harness import image_gen
    calls, queue = [], list(responses)

    def http(method, url, body, headers):
        calls.append((url, json.loads(body) if body else None))
        r = queue.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    memory = root / "memory"
    memory.mkdir(exist_ok=True)
    out = asyncio.run(image_gen.generate("a lantern", memory_dir=memory, environ=dict(env), _http=http))
    return out, calls


def test_models_to_try_are_the_catalogues_first_then_the_built_in(tmp_path):
    assert ib.models_for(tmp_path, "openai", {}) == ["gpt-image-2"]
    _catalogue(tmp_path, [_text("openai"), _image("openai", "img-flare"), _image("openai", "img-sunburst"),
                          _image("google", "banana-2")])
    assert ib.models_for(tmp_path, "openai", {}) == ["img-flare", "gpt-image-2"]
    assert ib.models_for(tmp_path, "gemini", {}) == ["banana-2", "gemini-2.5-flash-image"]
    assert ib.models_for(tmp_path, "openai", {"IMAGE_MODEL_OPENAI": "mine"}) == ["mine"]
    _catalogue(tmp_path, [_image("openai", "gpt-image-2")])
    assert ib.models_for(tmp_path, "openai", {}) == ["gpt-image-2"]


def test_generate_image_uses_the_catalogues_model(tmp_path):
    _catalogue(tmp_path, [_image("openai", "img-flare"), _image("openai", "img-sunburst")])
    out, calls = _generate(tmp_path, {"OPENAI_API_KEY": "k"}, [_openai_ok()])
    assert isinstance(out, list)
    assert len(calls) == 1 and calls[0][1]["model"] == "img-flare"


def test_generate_image_uses_the_catalogues_gemini_model(tmp_path):
    _catalogue(tmp_path, [_image("google", "banana-2")])
    out, calls = _generate(tmp_path, {"GEMINI_API_KEY": "g"}, [_gemini_ok()])
    assert isinstance(out, list)
    assert "/models/banana-2:generateContent" in calls[0][0]


def test_the_persons_own_model_setting_still_wins_and_is_the_only_attempt(tmp_path):
    _catalogue(tmp_path, [_image("openai", "img-flare")])
    out, calls = _generate(tmp_path, {"OPENAI_API_KEY": "k", "IMAGE_MODEL_OPENAI": "mine"},
                           [RuntimeError("no such model")])
    assert isinstance(out, str) and out.startswith("[image]") and "mine" in out
    assert [c[1]["model"] for c in calls] == ["mine"]


def test_a_catalogue_model_that_fails_falls_back_to_the_built_in_before_the_next_backend(tmp_path):
    _catalogue(tmp_path, [_image("openai", "img-flare"), _image("google", "banana-2")])
    out, calls = _generate(tmp_path, BOTH, [RuntimeError("404 unknown model"), _openai_ok()])
    assert isinstance(out, list)
    assert [c[1]["model"] for c in calls] == ["img-flare", "gpt-image-2"]
    assert all("api.openai.com" in c[0] for c in calls)


def test_every_failed_attempt_is_named_with_its_model(tmp_path):
    _catalogue(tmp_path, [_image("openai", "img-flare")])
    out, calls = _generate(tmp_path, {"OPENAI_API_KEY": "sk-secret-zzz"},
                           [RuntimeError("boom-1"), RuntimeError("boom-2")])
    assert isinstance(out, str) and out.startswith("[image]")
    assert "img-flare" in out and "gpt-image-2" in out and "boom-1" in out and "boom-2" in out
    assert "sk-secret-zzz" not in out


def test_the_state_names_the_model_each_callable_key_will_use(tmp_path):
    _catalogue(tmp_path, [_image("openai", "img-flare"), _image("google", "banana-2"), _image("nebius")])
    st = ib.state(tmp_path, {"openai": "OpenAI", "gemini": "Google", "nebius": "Nebius"},
                  {"IMAGE_MODEL_GEMINI": "mine"})
    assert [(b["slot"], b.get("model")) for b in st["backends"]] == [
        ("openai", "img-flare"), ("gemini", "mine"), ("nebius", None)]


# ── choosing among several image models: what Aedelsten says each is for ─────

def _row(provider, model, good_for=None, endpoints=None):
    row = _image(provider, model)
    if good_for is not None:
        row["good_for"] = good_for
    if endpoints is not None:
        row["modality"] = {"input": ["text"], "output": ["image"], "endpoints": endpoints}
    return row


def test_the_model_aedelsten_marks_good_for_image_generation_is_preferred(tmp_path):
    _catalogue(tmp_path, [
        _row("openai", "img-edit", good_for=["image_editing", "editing_precision"]),
        _row("openai", "img-make", good_for=["image_generation", "everyday_visuals"]),
    ])
    assert ib.models_for(tmp_path, "openai", {}) == ["img-make", "gpt-image-2"]


def test_without_good_for_the_first_listed_model_stands(tmp_path):
    _catalogue(tmp_path, [_row("openai", "img-a"), _row("openai", "img-b")])
    assert ib.models_for(tmp_path, "openai", {})[0] == "img-a"


def test_an_openai_model_that_lacks_the_endpoint_the_body_calls_is_not_chosen(tmp_path):
    _catalogue(tmp_path, [
        _row("openai", "img-live", good_for=["image_generation"], endpoints=["/v1/live/sessions"]),
        _row("openai", "img-gen", endpoints=["/v1/images/generations", "/v1/images/edits"]),
    ])
    assert ib.models_for(tmp_path, "openai", {}) == ["img-gen", "gpt-image-2"]
    # ...and when no listed model has it, the built-in default is all that is tried
    _catalogue(tmp_path, [_row("openai", "img-live", endpoints=["/v1/live/sessions"])])
    assert ib.models_for(tmp_path, "openai", {}) == ["gpt-image-2"]
    assert ib.capable(tmp_path) == {"openai"}       # still an image-capable key


def test_gemini_models_are_not_filtered_by_openai_style_endpoint_names(tmp_path):
    _catalogue(tmp_path, [_row("google", "banana-2", endpoints=["/v1/chat/completions"])])
    assert ib.models_for(tmp_path, "gemini", {})[0] == "banana-2"


def test_the_bodys_catalogue_copy_keeps_what_aedelsten_says_each_image_model_is_for(tmp_path, monkeypatch):
    from unittest.mock import patch
    from tower.app import create_tower

    class _Resp:
        def __init__(self, payload):
            self._payload = json.dumps(payload).encode()

        def read(self):
            return self._payload

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    live = {"models": [
        {"id": "gpt-image-x-a-edit", "provider": "openai", "status": "active", "tier": "fast",
         "purpose": "image", "features": ["image_generation", "image_editing"],
         "classification": {"good_for": ["image_editing"], "bad_for": [], "latency": "low"},
         "modality": {"input": ["text", "image"], "output": ["image"],
                      "endpoints": ["/v1/images/generations", "/v1/images/edits"]}},
        {"id": "gpt-image-x-b-make", "provider": "openai", "status": "active", "tier": "fast",
         "purpose": "image", "features": ["image_generation"],
         "classification": {"good_for": ["image_generation"], "bad_for": [], "latency": "low"},
         "modality": {"input": ["text"], "output": ["image"], "endpoints": ["/v1/images/generations"]}},
        {"id": "gpt-chat", "provider": "openai", "status": "active", "tier": "fast",
         "purpose": "text", "features": ["tool_use"]},
    ]}
    monkeypatch.delenv("AEDELGARD_AEDK", raising=False)
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    with patch("urllib.request.urlopen", return_value=_Resp(live)):
        create_tower(agent=None, scheduler=None)
    rows = {m["id"]: m for m in json.loads(
        (tmp_path / "aedelsten-catalogue.json").read_text(encoding="utf-8"))["models"]}
    assert rows["gpt-image-x-b-make"]["good_for"] == ["image_generation"]
    assert rows["gpt-image-x-b-make"]["modality"]["endpoints"] == ["/v1/images/generations"]
    # the cache is sorted by id, so a-edit is "first listed" — good_for decides instead
    assert ib.models_for(tmp_path, "openai", {})[0] == "gpt-image-x-b-make"
