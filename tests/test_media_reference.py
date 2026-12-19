"""SPEC_media.md — THE REFERENCE: private media by reference.

Planner-written acceptance tests, protected (THE DRONE LAW). No network.
"""
import asyncio
import base64
import hashlib
import json
import sys
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import media  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x01" * 64
PNG2 = b"\x89PNG\r\n\x1a\n" + b"\x02" * 64
MP3 = b"ID3" + b"\x00" * 64
MD = "# A poem\n\nnothing is burning\n".encode()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def b64(b):
    return base64.b64encode(b).decode()


@pytest.fixture(autouse=True)
def _no_mirror(monkeypatch):
    monkeypatch.delenv("AEDELGARD_MEDIA_MIRROR", raising=False)


def _registry_lines(mem):
    p = Path(mem) / "media" / "registry.jsonl"
    return [l for l in p.read_text().splitlines() if l.strip()] if p.exists() else []


# ── §2 the store ───────────────────────────────────────────────────────

def test_id_is_sha256_and_same_bytes_dedupe(tmp_path):
    a = media.register_bytes(tmp_path, PNG, "image", "image/png", "a.png")
    assert a["id"] == sha(PNG) == media.sha_of(PNG)
    assert a["size"] == len(PNG) and a["origin"] == "made"
    b = media.register_bytes(tmp_path, PNG, "image", "image/png", "other-name.png")
    assert b["id"] == a["id"] and b["path"] == a["path"]
    assert len(_registry_lines(tmp_path)) == 1
    assert len(list((tmp_path / "media" / "images").iterdir())) == 1
    assert media.get(tmp_path, a["id"])["abs_path"].endswith(a["name"])


def test_legacy_32_hex_ids_still_resolve(tmp_path):
    (tmp_path / "media" / "images").mkdir(parents=True)
    (tmp_path / "media" / "images" / "old.png").write_bytes(PNG)
    old = "a" * 32
    (tmp_path / "media" / "registry.jsonl").write_text(json.dumps({
        "id": old, "kind": "image", "media_type": "image/png", "name": "old.png",
        "path": "images/old.png", "ts": "2026-10-09T10:00:00+00:00", "source": "x"}) + "\n")
    assert media.get(tmp_path, old) is not None
    assert media.find_markers(f"x [media:{old}] y [media:{sha(PNG)}]") == [old, sha(PNG)]


def test_document_kind_and_validation(tmp_path):
    r = media.register_bytes(tmp_path, MD, "document", "text/markdown", "poem.md",
                             origin="imported")
    assert r["path"].startswith("documents/") and r["origin"] == "imported"
    with pytest.raises(ValueError):
        media.register_bytes(tmp_path, MD, "document", "application/x-sh", "x.sh")
    with pytest.raises(ValueError):
        media.register_bytes(tmp_path, PNG2, "image", "image/png", "x.png", origin="stolen")
    with pytest.raises(ValueError):
        media.register_bytes(tmp_path, PNG2, "video", "video/mp4", "x.mp4")


def test_caption_default_and_cap(tmp_path):
    r = media.register_bytes(tmp_path, PNG, "image", "image/png", "a.png")
    assert r["caption"].startswith("image, image/png,") and "KB" in r["caption"]
    r2 = media.register_bytes(tmp_path, PNG2, "image", "image/png", "b.png",
                              caption="  " + "x" * 900 + "  ")
    assert len(r2["caption"]) == 500


def test_prompt_kept_only_when_the_switch_is_on(tmp_path):
    assert media.settings(tmp_path) == {"keep_prompts": True}
    r = media.register_bytes(tmp_path, PNG, "image", "image/png", "a.png", prompt="a lantern")
    assert r["prompt"] == "a lantern"
    media.set_settings(tmp_path, keep_prompts=False)
    assert media.settings(tmp_path)["keep_prompts"] is False
    r2 = media.register_bytes(tmp_path, PNG2, "image", "image/png", "b.png", prompt="secret")
    assert "prompt" not in r2
    assert "secret" not in (tmp_path / "media" / "registry.jsonl").read_text()
    with pytest.raises(ValueError):
        media.set_settings(tmp_path, keep_prompts="yes")
    r3 = media.register_bytes(tmp_path, MP3, "audio", "audio/mpeg", "c.mp3", prompt="")
    assert "prompt" not in r3


def test_corrupt_settings_fall_back_to_defaults(tmp_path):
    (tmp_path / "media").mkdir()
    (tmp_path / "media" / "settings.json").write_text("{not json")
    assert media.settings(tmp_path) == {"keep_prompts": True}


def test_delete_is_a_tombstone_and_frees_the_id(tmp_path):
    r = media.register_bytes(tmp_path, PNG, "image", "image/png", "a.png")
    path = Path(media.get(tmp_path, r["id"])["abs_path"])
    assert media.delete(tmp_path, r["id"]) is True
    assert not path.exists()
    assert media.get(tmp_path, r["id"]) is None
    assert media.list_records(tmp_path) == []
    last = json.loads(_registry_lines(tmp_path)[-1])
    assert last["id"] == r["id"] and last["deleted"] is True and last["by"] == "person"
    assert media.delete(tmp_path, r["id"]) is False
    assert media.delete(tmp_path, "nothex") is False
    again = media.register_bytes(tmp_path, PNG, "image", "image/png", "a.png")
    assert media.get(tmp_path, again["id"]) is not None


def test_list_records_newest_first_with_missing_flag(tmp_path):
    a = media.register_bytes(tmp_path, PNG, "image", "image/png", "a.png")
    time.sleep(0.01)
    b = media.register_bytes(tmp_path, MP3, "audio", "audio/mpeg", "b.mp3")
    rows = media.list_records(tmp_path)
    assert [r["id"] for r in rows] == [b["id"], a["id"]]
    assert all("abs_path" not in r for r in rows)
    assert [r["id"] for r in media.list_records(tmp_path, kind="audio")] == [b["id"]]
    Path(tmp_path / "media" / a["path"]).unlink()
    rows = {r["id"]: r for r in media.list_records(tmp_path)}
    assert rows[a["id"]]["file_missing"] is True and rows[b["id"]]["file_missing"] is False
    assert len(media.list_records(tmp_path, limit=0)) == 1       # clamped to >= 1
    assert len(media.list_records(tmp_path, limit=10_000)) == 2


def test_public_list_and_ref_text(tmp_path):
    r = media.register_bytes(tmp_path, PNG, "image", "image/png", "a.png",
                             caption="a lantern", prompt="draw a lantern")
    [p] = media.public_list([media.get(tmp_path, r["id"])])
    assert set(p) == {"id", "kind", "media_type", "name", "url", "caption", "size",
                      "ts", "origin", "prompt", "day"}   # §8.1: day always
    assert p["url"] == f"/api/media/{r['id']}"
    assert str(tmp_path) not in json.dumps(p)
    t = media.ref_text(r)
    assert t.startswith(f"[media:{r['id']}] image, image/png, ") and t.endswith("— a lantern")


def test_mirror_copies_new_files_and_never_breaks(tmp_path, monkeypatch):
    mirror = tmp_path / "share"
    mirror.mkdir()
    monkeypatch.setenv("AEDELGARD_MEDIA_MIRROR", str(mirror))
    r = media.register_bytes(tmp_path / "mem", PNG, "image", "image/png", "a.png")
    d = mirror / "images" / r["ts"][:4] / r["ts"][5:7]   # §8.3: dated folders + sidecar
    assert (d / r["name"]).read_bytes() == PNG
    assert not [p for p in d.iterdir() if p.name not in (r["name"], r["name"] + ".json")]  # no temp left
    notdir = tmp_path / "a-file"
    notdir.write_text("x")
    monkeypatch.setenv("AEDELGARD_MEDIA_MIRROR", str(notdir))
    r2 = media.register_bytes(tmp_path / "mem", PNG2, "image", "image/png", "b.png")
    assert media.get(tmp_path / "mem", r2["id"]) is not None
    assert media.mirror(tmp_path / "mem", r2) is False


# ── §3 received media become references ────────────────────────────────

def _msg(img_bytes, text="look at this"):
    return [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                         "data": b64(img_bytes)}},
            {"type": "text", "text": text}]


def test_ingest_content_str_passthrough(tmp_path):
    assert media.ingest_content(tmp_path, "hello", "received:x") == ("hello", "hello", [])


def test_ingest_content_list(tmp_path):
    content = _msg(PNG)
    before = json.dumps(content)
    live, journal, ids = media.ingest_content(tmp_path, content, "received:tower")
    assert json.dumps(content) == before                     # input not mutated
    assert live == content                                    # the brain sees the image now
    assert ids == [sha(PNG)]
    assert journal[0] == {"type": "text", "text": media.ref_text(media.get(tmp_path, sha(PNG)))}
    assert journal[1] == content[1]
    rec = media.get(tmp_path, sha(PNG))
    assert rec["origin"] == "received" and rec["source"] == "received:tower"
    assert "base64" not in json.dumps(journal)


def test_ingest_keeps_a_block_it_cannot_store(tmp_path):
    bad = [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                        "data": "!!!not base64!!!"}}]
    live, journal, ids = media.ingest_content(tmp_path, bad, "received:x")
    assert live == bad and journal == bad and ids == []


def test_dehydrate_is_idempotent(tmp_path):
    c1, ids1 = media.dehydrate(tmp_path, _msg(PNG), "replay")
    c2, ids2 = media.dehydrate(tmp_path, _msg(PNG), "replay")
    assert c1 == c2 and ids1 == ids2 == [sha(PNG)]
    assert len(_registry_lines(tmp_path)) == 1
    assert media.get(tmp_path, sha(PNG))["origin"] == "imported"
    assert media.dehydrate(tmp_path, "plain text", "replay") == ("plain text", [])


def test_agent_wires_ingest_replay_and_rollover():
    src = (ROOT / "harness" / "agent.py").read_text(encoding="utf-8")
    replay_src = (ROOT / "harness" / "journal_replay.py").read_text(encoding="utf-8")
    assert "ingest_content" in src
    assert (src + "\n" + replay_src).count("dehydrate(") >= 2  # replay + rollover carry


# ── §4 look by reference ───────────────────────────────────────────────

def _real_png():
    PIL = pytest.importorskip("PIL")
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (20, 10), (10, 200, 30)).save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.parametrize("form", ["[media:{}]", "media:{}", "{}"])
def test_look_resolves_a_reference(tmp_path, form):
    from harness.look import look
    data = _real_png()
    r = media.register_bytes(tmp_path, data, "image", "image/png", "g.png")
    out = look(form.format(r["id"]), memory_dir=str(tmp_path))
    assert isinstance(out, list) and out[0]["type"] == "image"
    assert r["id"] in out[-1]["text"]


def test_look_reference_failures_are_honest_strings(tmp_path):
    from harness.look import look
    a = media.register_bytes(tmp_path, MP3, "audio", "audio/mpeg", "a.mp3")
    assert isinstance(look(f"[media:{a['id']}]", memory_dir=str(tmp_path)), str)
    assert isinstance(look(f"[media:{'f' * 64}]", memory_dir=str(tmp_path)), str)


def test_look_path_still_works(tmp_path):
    from harness.look import look
    p = tmp_path / "x.png"
    p.write_bytes(_real_png())
    assert isinstance(look(str(p)), list)


def test_tools_pass_memory_dir_to_look_and_describe_references():
    from harness import tools
    src = (ROOT / "harness" / "tools.py").read_text(encoding="utf-8")
    seg = src[src.index('elif name == "look"'):][:400]
    assert "memory_dir" in seg
    [d] = [t for t in tools.TOOL_DEFINITIONS if t["name"] == "look"]
    assert "[media:" in d["description"]


def test_the_mind_has_no_tool_to_delete_or_publish():
    from harness import tools
    names = {t["name"] for t in tools.TOOL_DEFINITIONS}
    assert not {n for n in names if any(w in n for w in ("delete_media", "share", "publish"))}
    for f in (ROOT / "harness").rglob("*.py"):
        assert "generate_presigned_url" not in f.read_text(encoding="utf-8", errors="ignore"), f


# ── §5 Tower doors ─────────────────────────────────────────────────────

@pytest.fixture
def tower(tmp_path, monkeypatch):
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path))
    from tower.app import create_tower
    app = create_tower(agent=None, scheduler=None)
    app.config["TESTING"] = True
    return app.test_client()


def test_tower_lists_downloads_and_deletes(tower, tmp_path):
    mem = tmp_path / "memory"
    r = media.register_bytes(mem, PNG, "image", "image/png", "a.png", caption="cap")
    j = tower.get("/api/media").get_json()
    assert j["count"] == 1 and j["items"][0]["id"] == r["id"] and j["items"][0]["caption"] == "cap"
    d = tower.get(f"/api/media/{r['id']}?download=1")
    assert d.status_code == 200 and "attachment" in d.headers["Content-Disposition"]
    assert r["name"] in d.headers["Content-Disposition"]
    assert tower.delete(f"/api/media/{r['id']}").get_json() == {"deleted": True}
    assert tower.get(f"/api/media/{r['id']}").status_code == 404
    assert tower.delete(f"/api/media/{r['id']}").status_code == 404


def test_tower_media_settings(tower, tmp_path, monkeypatch):
    assert tower.get("/api/media/settings").get_json() == {"keep_prompts": True, "mirror_dir": None}
    assert tower.post("/api/media/settings", json={"keep_prompts": False}).status_code == 200
    assert media.settings(tmp_path / "memory")["keep_prompts"] is False
    share = tmp_path / "share"
    share.mkdir()
    assert tower.post("/api/media/settings", json={"mirror_dir": str(share)}).status_code == 200
    assert f"AEDELGARD_MEDIA_MIRROR={share}" in (tmp_path / ".env").read_text()
    assert tower.get("/api/media/settings").get_json()["mirror_dir"] == str(share)
    for bad in ({"mirror_dir": "relative/dir"}, {"mirror_dir": str(tmp_path / "nope")},
                {"keep_prompts": "yes"}):
        assert tower.post("/api/media/settings", json=bad).status_code == 400, bad
    assert tower.post("/api/media/settings", json={"mirror_dir": ""}).status_code == 200
    assert tower.get("/api/media/settings").get_json()["mirror_dir"] is None


def test_the_media_page_has_the_gallery_and_its_settings():
    # Re-aimed 2026-11-27: the old home page's gallery is retired; the Media page is the gallery.
    html = (ROOT / "tower" / "templates" / "media.html").read_text(encoding="utf-8")
    assert "/api/media" in html and "DELETE" in html and "confirm(" in html
    assert "/api/media/settings" in html


# ── §5 Edge doors ──────────────────────────────────────────────────────

TOK = "k" * 43
H = {"X-Edge-Token": TOK}


@pytest.fixture()
def loop():
    lp = asyncio.new_event_loop()
    t = threading.Thread(target=lp.run_forever, daemon=True)
    t.start()
    yield lp
    lp.call_soon_threadsafe(lp.stop)


def _edge_app(tmp_path, monkeypatch, loop, agent=None):
    from harness.channels import ChannelHub
    from harness import ui_approval
    monkeypatch.setenv("AEDELGARD_DOTENV", str(tmp_path / ".env"))
    monkeypatch.setattr(ui_approval, "_closed", {})
    from tower.app import create_tower
    if agent is None:
        agent = MagicMock(conversations={})
        agent.channels = ChannelHub()
        agent.last_usage = {}
        agent.last_media = {}
        agent.journal.read_day = lambda day: []
    sched = MagicMock()
    sched._loop = loop
    app = create_tower(agent=agent, scheduler=sched)
    app.edge.saver = lambda tok: None
    app.edge.set_token(TOK)
    app.edge.media_dirs = [tmp_path / "media"]
    app.edge.trace_dir = tmp_path / "trace"
    (tmp_path / "media").mkdir(exist_ok=True)
    return app


def test_edge_media_panel_shape_and_signed_links(tmp_path, monkeypatch, loop):
    app = _edge_app(tmp_path, monkeypatch, loop)
    r = media.register_bytes(tmp_path, PNG, "image", "image/png", "a.png", prompt="a lantern")
    c = app.test_client()
    assert c.get("/api/edge/media").status_code == 403
    j = c.get("/api/edge/media", headers=H).get_json()
    assert j["count"] == 1
    [it] = j["items"]
    assert set(it) >= {"id", "type", "filename", "prompt", "model", "size_bytes",
                       "created_at", "file_missing", "url"}
    assert it["type"] == "image" and it["prompt"] == "a lantern" and it["file_missing"] is False
    assert it["url"].startswith("http://localhost/api/edge/file/") and TOK not in it["url"]
    got = c.get(it["url"].replace("http://localhost", ""))
    assert got.status_code == 200 and got.data == PNG


def test_edge_done_carries_turn_media(tmp_path, monkeypatch, loop):
    from harness.channels import ChannelHub
    r = media.register_bytes(tmp_path, PNG, "image", "image/png", "a.png")
    agent = MagicMock(conversations={})
    agent.channels = ChannelHub()
    agent.last_usage = {}
    agent.journal.read_day = lambda day: []
    agent.last_media = {}

    async def respond(content, channel_id=None, progress=None, turn_id=None, **kw):
        agent.last_media[channel_id] = [media.get(tmp_path, r["id"])]
        return "here it is"
    agent.respond = respond
    app = _edge_app(tmp_path, monkeypatch, loop, agent=agent)
    resp = app.test_client().post("/api/edge/stream", headers=H, json={"message": "draw"})
    evs = [json.loads(l[6:]) for l in resp.get_data(as_text=True).splitlines()
           if l.startswith("data: ")]
    done = evs[-1]
    assert done["t"] == "done"
    assert "[IMG]:http://localhost/api/edge/file/" in done["v"]
    assert done["media"][0]["id"] == r["id"] and TOK not in json.dumps(done)


# ── §6 moving minds ────────────────────────────────────────────────────

def test_dehydrate_journal(tmp_path):
    jd = tmp_path / "journal"
    jd.mkdir()
    big = PNG + b"\x03" * 6000                     # a real screenshot dwarfs its reference
    content = json.dumps(_msg(big, "see"), ensure_ascii=False)
    items = [
        {"id": "i1", "ts": "2026-10-09T10:00:00", "channel": "tower", "role": "user",
         "content": content, "meta": {"turn": "t1"}},
        {"id": "i2", "ts": "2026-10-09T10:00:01", "channel": "tower", "role": "assistant",
         "content": "a plain reply"},
    ]
    f = jd / "2026-10-09.jsonl"
    f.write_text(json.dumps(items[0]) + "\n" + "{broken line\n" + json.dumps(items[1]) + "\n")
    before = f.stat().st_size
    stats = media.dehydrate_journal(jd, tmp_path / "mem")
    assert stats["files"] == 1 and stats["blocks"] == 1
    assert stats["bytes_before"] == before and stats["bytes_after"] == f.stat().st_size < before
    lines = f.read_text().splitlines()
    assert lines[1] == "{broken line"
    one = json.loads(lines[0])
    assert one["id"] == "i1" and one["ts"] == items[0]["ts"]
    assert f"[media:{sha(big)}]" in one["content"] and "base64" not in one["content"]
    assert one["meta"] == {"turn": "t1", "media": [sha(big)]}
    assert json.loads(lines[2]) == items[1]
    rec = media.get(tmp_path / "mem", sha(big))
    assert rec["origin"] == "imported" and rec["source"] == "journal:2026-10-09"
    snap = f.read_bytes()
    again = media.dehydrate_journal(jd, tmp_path / "mem")
    assert again["blocks"] == 0 and f.read_bytes() == snap
