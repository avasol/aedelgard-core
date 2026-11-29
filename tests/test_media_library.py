"""SPEC_media.md §8 — THE LIBRARY: provenance, timeline, readable shared folder,
one look per made image, the maker, the agent wiring, and the /media page.

Planner-written acceptance tests, protected (THE DRONE LAW). No network.
"""
import asyncio
import base64
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import media  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x01" * 64
PNG2 = b"\x89PNG\r\n\x1a\n" + b"\x02" * 64
PNG3 = b"\x89PNG\r\n\x1a\n" + b"\x03" * 64
MP3 = b"ID3" + b"\x00" * 64


def sha(b):
    return hashlib.sha256(b).hexdigest()


@pytest.fixture(autouse=True)
def _no_mirror(monkeypatch):
    monkeypatch.delenv("AEDELGARD_MEDIA_MIRROR", raising=False)


GEN = {"tool": "generate_image", "backend": "openai", "model": "gpt-image-2", "size": "1024x1024"}


# ── 8.1 provenance ─────────────────────────────────────────────────────

def test_generator_based_on_and_revised_prompt_are_kept(tmp_path):
    a = media.register_bytes(tmp_path, PNG, "image", "image/png", "a.png", prompt="a lantern",
                             generator=dict(GEN, junk="x", n=3))
    assert a["generator"] == GEN
    b = media.register_bytes(tmp_path, PNG2, "image", "image/png", "b.png", prompt="bluer",
                             generator=GEN, based_on=f"[media:{a['id']}]",
                             revised_prompt="a blue lantern at dusk")
    assert b["based_on"] == a["id"] and b["revised_prompt"] == "a blue lantern at dusk"
    c = media.register_bytes(tmp_path, PNG3, "image", "image/png", "c.png", based_on="not-an-id")
    assert "based_on" not in c and "generator" not in c


def test_revised_prompt_obeys_keep_prompts(tmp_path):
    media.set_settings(tmp_path, keep_prompts=False)
    r = media.register_bytes(tmp_path, PNG, "image", "image/png", "a.png", prompt="p",
                             revised_prompt="rp")
    assert "prompt" not in r and "revised_prompt" not in r


def test_annotate_first_turn_wins_and_rejects_unknown(tmp_path):
    r = media.register_bytes(tmp_path, PNG, "image", "image/png", "a.png")
    got = media.annotate(tmp_path, r["id"], channel="tower", turn="t1", brain="anthropic:x",
                         path="../../etc", origin="received")
    assert got["channel"] == "tower" and got["turn"] == "t1" and got["brain"] == "anthropic:x"
    assert got["path"] == r["path"] and got["origin"] == "made"
    again = media.annotate(tmp_path, r["id"], channel="discord", turn="t2")
    assert again["channel"] == "tower" and again["turn"] == "t1"
    assert media.get(tmp_path, r["id"])["turn"] == "t1"
    assert media.annotate(tmp_path, "f" * 64, channel="x") is None
    media.delete(tmp_path, r["id"])
    assert media.annotate(tmp_path, r["id"], channel="x") is None


def test_annotate_turn_only_touches_made(tmp_path):
    made = media.register_bytes(tmp_path, PNG, "image", "image/png", "a.png")
    got = media.register_bytes(tmp_path, PNG2, "image", "image/png", "b.png", origin="received")
    n = media.annotate_turn(tmp_path, [made["id"], got["id"], "e" * 64], "tower", "t9", "b:m")
    assert n == 1
    assert media.get(tmp_path, made["id"])["turn"] == "t9"
    assert "turn" not in media.get(tmp_path, got["id"])
    assert media.annotate_turn(tmp_path, None, "c", "t", "b") == 0


def test_public_list_carries_provenance_and_day(tmp_path):
    a = media.register_bytes(tmp_path, PNG, "image", "image/png", "a.png", prompt="p",
                             generator=GEN, source="generate_image")
    media.annotate(tmp_path, a["id"], channel="tower", turn="t1", brain="b:m")
    [it] = media.public_list(media.list_records(tmp_path))
    assert it["generator"] == GEN and it["channel"] == "tower" and it["brain"] == "b:m"
    assert it["source"] == "generate_image" and it["day"] == it["ts"][:10]
    assert "path" not in it and "abs_path" not in it


# ── 8.2 the timeline query ─────────────────────────────────────────────

def _seed(tmp_path):
    out = []
    for i in range(5):
        data = b"\x89PNG\r\n\x1a\n" + bytes([i]) * 70
        out.append(media.register_bytes(tmp_path, data, "image", "image/png", f"i{i}.png",
                                        prompt=f"lantern number {i}" if i % 2 else f"tree {i}",
                                        generator=GEN if i % 2 else None))
    out.append(media.register_bytes(tmp_path, MP3, "audio", "audio/mpeg", "v.mp3",
                                    origin="received", caption="a voice note"))
    return out


def test_query_filters_and_pages(tmp_path):
    recs = _seed(tmp_path)
    j = media.query(tmp_path)
    assert j["count"] == 6 and j["next_before"] is None
    assert [i["id"] for i in j["items"]][0] == recs[-1]["id"]
    assert {i["kind"] for i in media.query(tmp_path, kind="audio")["items"]} == {"audio"}
    assert media.query(tmp_path, origin="received")["count"] == 1
    lant = media.query(tmp_path, q="LANTERN")["items"]
    assert len(lant) == 2 and all("lantern" in i["prompt"] for i in lant)
    assert media.query(tmp_path, q="gpt-image")["count"] == 2
    p1 = media.query(tmp_path, limit=4)
    assert p1["count"] == 4 and p1["next_before"] == p1["items"][-1]["ts"]
    p2 = media.query(tmp_path, before=p1["next_before"], limit=4)
    assert p2["count"] == 2 and p2["next_before"] is None
    assert not {i["id"] for i in p1["items"]} & {i["id"] for i in p2["items"]}


# ── 8.3 the shared folder, readable ────────────────────────────────────

def test_mirror_is_dated_with_a_sidecar_and_untouched_bytes(tmp_path, monkeypatch):
    share = tmp_path / "share"
    share.mkdir()
    monkeypatch.setenv("AEDELGARD_MEDIA_MIRROR", str(share))
    r = media.register_bytes(tmp_path / "mem", PNG, "image", "image/png", "a.png",
                             prompt="a lantern", generator=GEN)
    d = share / "images" / r["ts"][:4] / r["ts"][5:7]
    assert (d / r["name"]).read_bytes() == PNG
    side = json.loads((d / (r["name"] + ".json")).read_text())
    assert side["id"] == r["id"] and side["prompt"] == "a lantern" and side["generator"] == GEN
    assert "path" not in side and "abs_path" not in side
    media.annotate(tmp_path / "mem", r["id"], channel="tower", turn="t1")
    side = json.loads((d / (r["name"] + ".json")).read_text())
    assert side["channel"] == "tower"
    assert sorted(p.name for p in d.iterdir()) == sorted([r["name"], r["name"] + ".json"])


# ── 8.4 one look per made image ────────────────────────────────────────

def _img_block(data):
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                        "data": base64.b64encode(data).decode()}}


def test_settle_turn_replaces_made_images_only_from_start(tmp_path):
    r = media.register_bytes(tmp_path, PNG, "image", "image/png", "a.png", caption="lantern")
    old = media.register_bytes(tmp_path, PNG2, "image", "image/png", "b.png")
    made = {"type": "tool_result", "tool_use_id": "t1",
            "content": [_img_block(PNG), {"type": "text", "text": f"Image made. {media.marker(r['id'])}"}]}
    earlier = {"type": "tool_result", "tool_use_id": "t0",
               "content": [_img_block(PNG2), {"type": "text", "text": media.marker(old["id"])}]}
    person = [_img_block(PNG3), {"type": "text", "text": "look at this"}]
    msgs = [{"role": "user", "content": [earlier]},
            {"role": "user", "content": person},
            {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "generate_image", "input": {}}]},
            {"role": "user", "content": [made]}]
    n = media.settle_turn(tmp_path, msgs, 1)
    assert n == 1
    inner = msgs[3]["content"][0]["content"]
    assert [b["type"] for b in inner] == ["text", "text"]
    assert inner[0]["text"] == media.ref_text(media.get(tmp_path, r["id"]))
    assert msgs[3]["content"][0]["tool_use_id"] == "t1"
    assert msgs[0]["content"][0]["content"][0]["type"] == "image"   # before start: untouched
    assert msgs[1]["content"][0]["type"] == "image"                 # a person's image: untouched
    assert media.settle_turn(tmp_path, msgs, 1) == 0
    assert media.settle_turn(tmp_path, None, 0) == 0
    assert media.settle_turn(tmp_path, [{"role": "user", "content": "x"}, 5], 0) == 0


def test_settle_turn_leaves_unregistered_markers(tmp_path):
    tr = {"type": "tool_result", "tool_use_id": "t",
          "content": [_img_block(PNG), {"type": "text", "text": media.marker("a" * 64)}]}
    msgs = [{"role": "user", "content": [tr]}]
    assert media.settle_turn(tmp_path, msgs, 0) == 0
    assert tr["content"][0]["type"] == "image"


# ── 8.5 the maker ──────────────────────────────────────────────────────

BIG = b"\x89PNG\r\n\x1a\n" + b"\x07" * 5000


def test_maker_keeps_original_and_records_generator(tmp_path, monkeypatch):
    from harness import image_gen

    async def fake_http(method, url, payload, headers):
        return json.dumps({"data": [{"b64_json": base64.b64encode(BIG).decode(),
                                     "revised_prompt": "a lantern, revised"}]}).encode()

    # the copy shown to the model may differ; the library must keep the vendor's bytes
    monkeypatch.setattr(image_gen, "_prepare_image", lambda d, t: (b"\x89PNG\r\n\x1a\nsmall", t))
    parent = media.register_bytes(tmp_path, PNG, "image", "image/png", "p.png")
    out = asyncio.run(image_gen.generate(
        "a lantern", "1024x1024", memory_dir=tmp_path, based_on=f"[media:{parent['id']}]",
        environ={"OPENAI_API_KEY": "sk-test", "IMAGE_MODEL_OPENAI": "gpt-image-9"},
        _http=fake_http))
    assert isinstance(out, list)
    rec = media.get(tmp_path, sha(BIG))
    assert rec is not None and Path(rec["abs_path"]).read_bytes() == BIG
    assert rec["generator"] == {"tool": "generate_image", "backend": "openai",
                                "model": "gpt-image-9", "size": "1024x1024"}
    assert rec["based_on"] == parent["id"] and rec["revised_prompt"] == "a lantern, revised"
    assert rec["prompt"] == "a lantern"
    shown = [b for b in out if b.get("type") == "image"][0]
    assert base64.b64decode(shown["source"]["data"]) == b"\x89PNG\r\n\x1a\nsmall"


def test_tool_schema_has_based_on():
    from harness import tools
    [t] = [t for t in tools._ABILITY_TOOL_DEFINITIONS if t["name"] == "generate_image"]
    props = t["input_schema"]["properties"]
    assert "based_on" in props and props["based_on"]["type"] == "string"
    assert t["input_schema"]["required"] == ["prompt"]
    src = (ROOT / "harness" / "tools.py").read_text()
    i = src.index('elif name == "generate_image"')
    assert "based_on" in src[i:i + 500]


# ── 8.6 the agent ──────────────────────────────────────────────────────

def test_agent_annotates_and_settles_after_each_collection():
    src = (ROOT / "harness" / "agent.py").read_text()
    calls = [i for i in range(len(src)) if src.startswith("self._collect_turn_media(", i)]
    assert len(calls) >= 2
    for i in calls:
        window = src[i:i + 900]
        assert "annotate_turn(" in window and "settle_turn(" in window


# ── 8.7 the page ───────────────────────────────────────────────────────

@pytest.fixture
def tower(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path))
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


def test_media_page_renders(tower):
    r = tower.get("/media")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    for needle in ("/api/media", 'loading="lazy"', "next_before", "confirm(", "<details",
                   "based_on", "#m-", "Load more", "Made", "Received", "Imported"):
        assert needle in html, needle


def test_api_media_query_params(tower, tmp_path):
    _seed(tmp_path / "memory")
    j = tower.get("/api/media?kind=image&q=lantern&limit=1").get_json()
    assert j["count"] == 1 and j["next_before"] and j["items"][0]["kind"] == "image"
    j2 = tower.get(f"/api/media?kind=image&q=lantern&before={j['next_before']}").get_json()
    assert j2["count"] == 1 and j2["next_before"] is None
    assert tower.get("/api/media?origin=received").get_json()["count"] == 1


def test_menus_open_the_media_page():
    chat = (ROOT / "tower" / "templates" / "chat.html").read_text()
    i = chat.index('id="aspMedia"')
    assert "/media" in chat[i:i + 400]


def test_edge_model_comes_from_generator():
    src = (ROOT / "tower" / "edge.py").read_text()
    assert "generator" in src


def test_annotate_that_changes_nothing_writes_nothing(tmp_path):
    # look([media:id]) results carry markers of old media; annotating them every turn
    # must not grow the registry when there is nothing new to record.
    r = media.register_bytes(tmp_path, PNG, "image", "image/png", "a.png")
    media.annotate(tmp_path, r["id"], channel="tower", turn="t1", brain="b")
    p = tmp_path / "media" / "registry.jsonl"
    before = p.read_text()
    got = media.annotate(tmp_path, r["id"], channel="discord", turn="t2", brain="c")
    assert got["turn"] == "t1" and p.read_text() == before
    assert media.annotate_turn(tmp_path, [r["id"]], "x", "t3", "d") == 0
    assert p.read_text() == before


def test_media_page_is_a_grid_of_tiles():
    # One picture must not fill the screen: a library is a grid of tiles by day,
    # the full picture opens on click.
    html = (ROOT / "tower" / "templates" / "media.html").read_text()
    assert "grid-template-columns" in html and "auto-fill" in html
    assert "object-fit" in html and "aspect-ratio" in html
    assert 'id="viewer"' in html   # the full-size view, opened from a tile
