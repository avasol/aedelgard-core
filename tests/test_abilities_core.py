"""SPEC_abilities.md §2, §5, §6 — media store, generate_image, council_consult.

Acceptance tests written before the code (THE DRONE LAW). No network: every
vendor call is injected.
"""
import asyncio
import base64
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
MP3 = b"ID3" + b"\x00" * 64


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# ── §2 media ──────────────────────────────────────────────────────────────

def test_media_register_bytes_writes_file_and_registry(tmp_path):
    from harness import media
    rec = media.register_bytes(tmp_path, PNG, "image", "image/png", "a cat/../x.png",
                               source="test")
    # SPEC_media.md §2: the id is the sha256 of the bytes (64 hex).
    assert len(rec["id"]) == 64 and all(c in "0123456789abcdef" for c in rec["id"])
    assert rec["kind"] == "image" and rec["media_type"] == "image/png"
    assert rec["source"] == "test"
    assert "/" in rec["path"] and not rec["path"].startswith("/")
    assert ".." not in rec["path"]
    f = tmp_path / "media" / rec["path"]
    assert f.is_file() and f.read_bytes() == PNG
    assert f.parent.name == "images"
    lines = (tmp_path / "media" / "registry.jsonl").read_text().splitlines()
    assert json.loads(lines[-1])["id"] == rec["id"]


def test_media_audio_goes_to_audios(tmp_path):
    from harness import media
    rec = media.register_bytes(tmp_path, MP3, "audio", "audio/mpeg", "hello.mp3")
    assert (tmp_path / "media" / rec["path"]).parent.name == "audios"


def test_media_rejects_bad_kind_and_oversize(tmp_path):
    from harness import media
    with pytest.raises(ValueError):
        media.register_bytes(tmp_path, PNG, "video", "video/mp4", "x")
    with pytest.raises(ValueError):
        media.register_bytes(tmp_path, b"\x00" * (media.MAX_BYTES + 1), "image",
                             "image/png", "big.png")


def test_media_get_roundtrip_and_refusals(tmp_path):
    from harness import media
    rec = media.register_bytes(tmp_path, PNG, "image", "image/png", "x.png")
    got = media.get(tmp_path, rec["id"])
    assert got["id"] == rec["id"]
    assert Path(got["abs_path"]).read_bytes() == PNG
    assert media.get(tmp_path, "nothex!") is None
    assert media.get(tmp_path, "0" * 32) is None
    assert media.get(tmp_path, "../../etc/passwd") is None
    # a registry line pointing outside media/ is refused
    evil = {"id": "a" * 32, "kind": "image", "media_type": "image/png",
            "name": "e", "path": "../../outside.png", "ts": "", "source": ""}
    (tmp_path / "outside.png").write_bytes(PNG)
    with open(tmp_path / "media" / "registry.jsonl", "a") as fh:
        fh.write(json.dumps(evil) + "\n")
    assert media.get(tmp_path, "a" * 32) is None
    # missing file is refused
    (tmp_path / "media" / rec["path"]).unlink()
    assert media.get(tmp_path, rec["id"]) is None


def test_media_register_file_copies(tmp_path):
    from harness import media
    src = tmp_path / "src.png"
    src.write_bytes(PNG)
    rec = media.register_file(tmp_path, src, "image", "image/png")
    assert src.is_file()
    assert (tmp_path / "media" / rec["path"]).read_bytes() == PNG


def test_media_markers():
    from harness import media
    a, b = "1" * 32, "2" * 32
    assert media.marker(a) == f"[media:{a}]"
    text = f"x [media:{a}] y [media:{b}] z [media:{a}] [media:short]"
    assert media.find_markers(text) == [a, b]
    assert media.find_markers(None) == []
    assert media.find_markers(42) == []


def test_media_sniff():
    from harness import media
    assert media.sniff(PNG) == "image/png"
    assert media.sniff(b"\xff\xd8\xff\xe0" + b"\x00" * 8) == "image/jpeg"
    assert media.sniff(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp"
    assert media.sniff(MP3) == "audio/mpeg"
    assert media.sniff(b"\xff\xfb\x90\x00") == "audio/mpeg"
    assert media.sniff(b"RIFF\x00\x00\x00\x00WAVEfmt ") == "audio/wav"
    assert media.sniff(b"OggS\x00\x02") == "audio/ogg"
    assert media.sniff(b"hello") is None


# ── §5 generate_image ─────────────────────────────────────────────────────

class FakeHTTP:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, url, body, headers):
        self.calls.append((method, url, body, headers))
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _openai_ok():
    return json.dumps({"data": [{"b64_json": base64.b64encode(PNG).decode()}]}).encode()


def _gemini_ok():
    return json.dumps({"candidates": [{"content": {"parts": [
        {"text": "here"},
        {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(PNG).decode()}},
    ]}}]}).encode()


def _blocks_text(blocks):
    return " ".join(b.get("text", "") for b in blocks if b.get("type") == "text")


def test_image_openai_success(tmp_path):
    from harness import image_gen, media
    http = FakeHTTP([_openai_ok()])
    env = {"OPENAI_API_KEY": "sk-test-123"}
    out = run(image_gen.generate("a lantern", memory_dir=tmp_path, environ=env, _http=http))
    assert isinstance(out, list)
    assert any(b.get("type") == "image" for b in out)
    text = _blocks_text(out)
    ids = media.find_markers(text)
    assert len(ids) == 1
    rec = media.get(tmp_path, ids[0])
    assert rec["kind"] == "image" and rec["source"] == "generate_image"
    method, url, body, headers = http.calls[0]
    assert method == "POST" and url == "https://api.openai.com/v1/images/generations"
    payload = json.loads(body)
    assert payload["model"] == "gpt-image-2" and payload["prompt"] == "a lantern"
    assert payload["size"] == "1024x1024"
    assert headers["Authorization"] == "Bearer sk-test-123"
    assert "openai" in text.lower()


def test_image_model_and_size_override(tmp_path):
    from harness import image_gen
    http = FakeHTTP([_openai_ok()])
    env = {"OPENAI_API_KEY": "k", "IMAGE_MODEL_OPENAI": "gpt-image-9"}
    run(image_gen.generate("x", size="1536x1024", memory_dir=tmp_path, environ=env, _http=http))
    payload = json.loads(http.calls[0][2])
    assert payload["model"] == "gpt-image-9" and payload["size"] == "1536x1024"


def test_image_bad_size_falls_back_to_square(tmp_path):
    from harness import image_gen
    http = FakeHTTP([_openai_ok()])
    run(image_gen.generate("x", size="9x9", memory_dir=tmp_path,
                           environ={"OPENAI_API_KEY": "k"}, _http=http))
    assert json.loads(http.calls[0][2])["size"] == "1024x1024"


def test_image_falls_back_to_gemini(tmp_path):
    from harness import image_gen, media
    http = FakeHTTP([RuntimeError("429 quota"), _gemini_ok()])
    env = {"OPENAI_API_KEY": "k", "GEMINI_API_KEY": "g-key"}
    out = run(image_gen.generate("x", memory_dir=tmp_path, environ=env, _http=http))
    assert isinstance(out, list)
    assert len(media.find_markers(_blocks_text(out))) == 1
    assert "generativelanguage.googleapis.com" in http.calls[1][1]
    assert "gemini-2.5-flash-image" in http.calls[1][1]
    assert "gemini" in _blocks_text(out).lower()


def test_image_gemini_first_when_brain_is_gemini(tmp_path):
    from harness import image_gen
    http = FakeHTTP([_gemini_ok()])
    env = {"OPENAI_API_KEY": "k", "GEMINI_API_KEY": "g", "AGENT_PROVIDER": "gemini"}
    run(image_gen.generate("x", memory_dir=tmp_path, environ=env, _http=http))
    assert len(http.calls) == 1 and "generativelanguage" in http.calls[0][1]


def test_image_all_fail_is_string_without_keys(tmp_path):
    from harness import image_gen
    http = FakeHTTP([RuntimeError("boom-openai"), RuntimeError("boom-gemini")])
    env = {"OPENAI_API_KEY": "sk-secret-zzz", "GEMINI_API_KEY": "g-secret-yyy"}
    out = run(image_gen.generate("x", memory_dir=tmp_path, environ=env, _http=http))
    assert isinstance(out, str) and out.startswith("[image]")
    assert "boom-openai" in out and "boom-gemini" in out
    assert "sk-secret-zzz" not in out and "g-secret-yyy" not in out


def test_image_no_keys_is_string(tmp_path):
    from harness import image_gen
    out = run(image_gen.generate("x", memory_dir=tmp_path, environ={}, _http=FakeHTTP([])))
    assert isinstance(out, str) and out.startswith("[image]")


def test_image_available():
    from harness import image_gen
    assert image_gen.available({}) is False
    assert image_gen.available({"OPENAI_API_KEY": "k"}) is True
    assert image_gen.available({"GOOGLE_API_KEY": "k"}) is True


# ── §6 council_consult ────────────────────────────────────────────────────

class FakeProvider:
    def __init__(self, text="I disagree, plainly.", fail=None):
        self.text, self.fail, self.calls = text, fail, []

    async def complete(self, **kw):
        self.calls.append(kw)
        if self.fail:
            raise self.fail
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text=self.text)] if self.text else [],
            stop_reason="end_turn",
            usage=SimpleNamespace(input_tokens=10, output_tokens=5,
                                  cache_creation_input_tokens=0, cache_read_input_tokens=0))


def test_council_held_advisors():
    from harness import council
    env = {"OPENAI_API_KEY": "k", "GOOGLE_API_KEY": "g", "BERGET_API_KEY": "b"}
    assert council.held_advisors(env) == ["berget", "gemini", "openai"]
    assert council.held_advisors({}) == []


def test_council_consult_happy_path(tmp_path):
    from harness import council
    prov = FakeProvider()
    made = []

    def factory(slot):
        made.append(slot)
        return prov

    ranker = lambda slot: [{"provider": slot, "model_id": "gpt-best"}]
    out = run(council.consult("openai", "Is this wise?", "Some context",
                              environ={"OPENAI_API_KEY": "k"}, memory_dir=tmp_path,
                              _provider_factory=factory, _ranker=ranker))
    assert made == ["openai"]
    assert "I disagree, plainly." in out and "gpt-best" in out
    kw = prov.calls[0]
    assert kw["model"] == "gpt-best" and kw["tools"] == [] and kw["max_tokens"] == 6000
    user = kw["messages"][0]["content"]
    assert "Is this wise?" in user and "Some context" in user
    assert "not a vote" in kw["system"].lower()
    ledger = (tmp_path / "cost_ledger.jsonl")
    assert ledger.is_file() and "gpt-best" in ledger.read_text()


def test_council_model_override_and_no_rank(tmp_path):
    from harness import council
    prov = FakeProvider()
    env = {"BERGET_API_KEY": "b", "COUNCIL_MODEL_BERGET": "mistral-big"}
    run(council.consult("berget", "q", environ=env, memory_dir=tmp_path,
                        _provider_factory=lambda s: prov, _ranker=lambda s: []))
    assert prov.calls[0]["model"] == "mistral-big"
    prov2 = FakeProvider()
    run(council.consult("berget", "q", environ={"BERGET_API_KEY": "b"}, memory_dir=tmp_path,
                        _provider_factory=lambda s: prov2, _ranker=lambda s: []))
    assert prov2.calls[0]["model"] is None


def test_council_ranker_accepts_id_key(tmp_path):
    from harness import council
    prov = FakeProvider()
    run(council.consult("openai", "q", environ={"OPENAI_API_KEY": "k"}, memory_dir=tmp_path,
                        _provider_factory=lambda s: prov,
                        _ranker=lambda s: [{"provider": s, "id": "gpt-x"}]))
    assert prov.calls[0]["model"] == "gpt-x"


def test_council_refusals_never_raise(tmp_path):
    from harness import council
    env = {"OPENAI_API_KEY": "k"}
    out = run(council.consult("saruman", "q", environ=env, memory_dir=tmp_path,
                              _provider_factory=lambda s: FakeProvider(), _ranker=lambda s: []))
    assert out.startswith("[council]") and "openai" in out
    out = run(council.consult("gemini", "q", environ=env, memory_dir=tmp_path,
                              _provider_factory=lambda s: FakeProvider(), _ranker=lambda s: []))
    assert out.startswith("[council]")
    out = run(council.consult("openai", "q", environ=env, memory_dir=tmp_path,
                              _provider_factory=lambda s: FakeProvider(fail=RuntimeError("503 down")),
                              _ranker=lambda s: []))
    assert out.startswith("[council]") and "503 down" in out
    out = run(council.consult("openai", "q", environ=env, memory_dir=tmp_path,
                              _provider_factory=lambda s: FakeProvider(text=""),
                              _ranker=lambda s: []))
    assert out.startswith("[council]")

    def boom(slot):
        raise RuntimeError("cannot build")
    out = run(council.consult("openai", "q", environ=env, memory_dir=tmp_path,
                              _provider_factory=boom, _ranker=lambda s: []))
    assert out.startswith("[council]") and "cannot build" in out


# ── tool surface ──────────────────────────────────────────────────────────

_ALL_KEYS = ("OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "ANTHROPIC_API_KEY",
             "MISTRAL_API_KEY", "BERGET_API_KEY", "NEBIUS_API_KEY", "MELIOUS_API_KEY")


def _names():
    from harness import tools
    return {t["name"] for t in tools.visible_tool_definitions()}


def test_tools_hidden_without_keys(monkeypatch):
    for k in _ALL_KEYS:
        monkeypatch.delenv(k, raising=False)
    names = _names()
    assert "generate_image" not in names and "council_consult" not in names


def test_tools_visible_with_keys(monkeypatch):
    for k in _ALL_KEYS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BERGET_API_KEY", "b")
    names = _names()
    assert "council_consult" in names and "generate_image" not in names
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    names = _names()
    assert "council_consult" in names and "generate_image" in names


def test_tool_descriptions_are_honest(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    from harness import tools
    defs = {t["name"]: t for t in tools.visible_tool_definitions()}
    for name in ("council_consult", "generate_image"):
        d = defs[name]["description"].lower()
        assert "leaves this machine" in d
    props = defs["council_consult"]["input_schema"]["properties"]
    assert set(props) >= {"advisor", "question", "context"}
    assert defs["council_consult"]["input_schema"]["required"] == ["advisor", "question"]
    assert defs["generate_image"]["input_schema"]["required"] == ["prompt"]


def test_execute_tool_routes(monkeypatch, tmp_path):
    from harness import tools, council, image_gen
    seen = {}

    async def fake_consult(advisor, question, context="", **kw):
        seen["consult"] = (advisor, question, context, kw.get("memory_dir"))
        return "ok-c"

    async def fake_gen(prompt, size="1024x1024", **kw):
        seen["gen"] = (prompt, size, kw.get("memory_dir"))
        return "ok-g"

    monkeypatch.setattr(council, "consult", fake_consult)
    monkeypatch.setattr(image_gen, "generate", fake_gen)
    mm = SimpleNamespace(memory_dir=tmp_path)
    assert run(tools.execute_tool("council_consult",
                                  {"advisor": "openai", "question": "q"},
                                  memory_manager=mm)) == "ok-c"
    assert seen["consult"][:3] == ("openai", "q", "")
    assert Path(seen["consult"][3]) == tmp_path
    assert run(tools.execute_tool("generate_image", {"prompt": "p", "size": "1536x1024"},
                                  memory_manager=mm)) == "ok-g"
    assert seen["gen"][:2] == ("p", "1536x1024")
    assert Path(seen["gen"][2]) == tmp_path
