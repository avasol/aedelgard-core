"""THE SOUL GALLERY — pick who your mind is from ready-made souls.

harness/soul_gallery.py reads the stock souls shipped in config/soul_templates/
and the souls this body set aside in <data>/soul_archive/. tower/soul_routes.py
serves them:

    GET  /api/soul/gallery   the current soul, the stock souls, the archive
    POST /api/soul/choose    {"template": id} or {"archive": name}

Choosing never loses a soul: a SOUL.md that is not already a stock soul or an
archived one is copied into the archive before it is replaced. "None" is a
card with no file: it leaves SOUL.md empty, and a new body is born with it.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "config" / "soul_templates"
GROWN = "# SOUL.md\n\nI grew this soul over many conversations.\n"


@pytest.fixture
def body():
    from _prompt_body import make_tower
    root, memory, client = make_tower(traced=0)
    (root / "config" / "SOUL.md").write_text(GROWN, encoding="utf-8")
    return root, memory, client


def _soul(root):
    return (root / "config" / "SOUL.md").read_text(encoding="utf-8")


def _archive(root):
    d = root / "soul_archive"
    return sorted(p.name for p in d.glob("*.md")) if d.is_dir() else []


# ── the stock souls ──────────────────────────────────────────────────────────

def test_the_gallery_ships_galadriel_the_seed_and_at_least_six_more():
    from harness import soul_gallery
    stock = soul_gallery.list_templates()
    ids = [t["id"] for t in stock]
    assert len(ids) == len(set(ids))
    assert "galadriel" in ids and "seed" in ids
    assert len(ids) >= 8, ids
    for t in stock:
        assert t["title"].strip() and t["tagline"].strip(), t["id"]
        assert len(t["tagline"]) <= 90, t["id"]


def test_none_comes_first_and_is_the_one_a_new_body_is_born_with():
    from harness import soul_gallery
    stock = soul_gallery.list_templates()
    assert stock[0]["id"] == "none"
    assert stock[0]["content"] == "" and stock[0]["tokens"] == 0
    assert (ROOT / "config" / "SOUL.md").read_bytes() == b""
    assert soul_gallery.gallery(ROOT / "config", ROOT / "no-data")["current"]["template"] == "none"


def test_the_cards_named_by_the_operator_follow_none_in_order():
    from harness import soul_gallery
    titles = [t["title"] for t in soul_gallery.list_templates()]
    assert titles[:4] == ["None", "Galadriel", "Arnold", "Jeeves"]
    assert len(titles) == 8


def test_every_card_carries_its_cost_its_portrait_and_nothing_more():
    from harness import soul_gallery
    static = ROOT / "tower" / "static"
    for t in soul_gallery.list_templates():
        assert t["tokens"] == (len(t["content"]) + 3) // 4, t["id"]
        assert t["sigil"] and (static / t["art"].removeprefix("/static/")).is_file(), t["id"]
        assert not {"rarity", "stats", "special"} & set(t), t["id"]     # a portrait and a name, no game


def test_every_stock_soul_keeps_the_floor_every_soul_shares():
    from harness import soul_gallery
    for t in soul_gallery.list_templates():
        if t["id"] == "none":
            continue                                     # adds nothing at all
        text = t["content"]
        assert text.startswith("# SOUL.md"), t["id"]
        assert "MEMORY.md" in text, t["id"]              # calls the person by their chosen name
        assert "Honesty above" in text, t["id"]          # guardian before agreeable
        assert "scalpel" in text.lower(), t["id"]        # short answers
        assert 600 < len(text) < 6000, t["id"]


def test_no_stock_soul_carries_private_or_code_owned_text():
    from harness import soul_gallery
    from test_no_private_names import _forbidden_hashes, _has_forbidden
    hashes = _forbidden_hashes()                     # private names, kept as digests only
    banned = ("Discord", "Palace Protocol", "/api/scheduler", "localhost:8080",
              "palace_kg_invalidate")
    for t in soul_gallery.list_templates():
        assert _has_forbidden(t["content"], hashes) is None, t["id"]
        for word in banned:
            assert word not in t["content"], (t["id"], word)


# ── choosing ─────────────────────────────────────────────────────────────────

def test_choosing_a_stock_soul_archives_the_grown_one_and_writes_the_choice(body):
    root, _, client = body
    r = client.post("/api/soul/choose", json={"template": "galadriel"})
    assert r.status_code == 200
    d = r.get_json()
    gal = (TEMPLATES / "galadriel.md").read_text(encoding="utf-8")
    assert _soul(root) == gal
    names = _archive(root)
    assert len(names) == 1 and re.fullmatch(r"SOUL-\d{8}-\d{6}(-\d+)?\.md", names[0])
    assert (root / "soul_archive" / names[0]).read_text(encoding="utf-8") == GROWN
    assert d["archived"] == names[0]
    assert d["current"]["template"] == "galadriel"
    assert [a["name"] for a in d["archive"]] == names


def test_a_stock_soul_is_never_archived_and_a_soul_is_never_archived_twice(body):
    root, _, client = body
    client.post("/api/soul/choose", json={"template": "galadriel"})   # grown soul -> archive
    client.post("/api/soul/choose", json={"template": "seed"})        # galadriel is stock: not archived
    assert len(_archive(root)) == 1
    name = _archive(root)[0]
    client.post("/api/soul/choose", json={"archive": name})           # restore the grown soul
    assert _soul(root) == GROWN
    client.post("/api/soul/choose", json={"template": "seed"})        # it is archived already
    assert _archive(root) == [name]


def test_an_archived_soul_can_be_restored(body):
    root, _, client = body
    name = client.post("/api/soul/choose", json={"template": "galadriel"}).get_json()["archived"]
    d = client.post("/api/soul/choose", json={"archive": name}).get_json()
    assert _soul(root) == GROWN
    assert d["current"]["archive"] == name and d["current"]["template"] is None


def test_choose_refuses_what_it_does_not_know(body):
    root, _, client = body
    for payload in ({"template": "nobody"}, {"template": "../SOUL"}, {"archive": "../config/SOUL.md"},
                    {"archive": "SOUL-20260101-000000.md"}):
        assert client.post("/api/soul/choose", json=payload).status_code == 404, payload
    assert client.post("/api/soul/choose", json={}).status_code == 400
    assert _soul(root) == GROWN and _archive(root) == []


def test_the_gallery_names_the_current_soul(body):
    root, _, client = body
    d = client.get("/api/soul/gallery").get_json()
    assert d["current"]["template"] is None and d["current"]["archive"] is None
    assert d["current"]["content"] == GROWN
    assert {t["id"] for t in d["templates"]} >= {"galadriel", "seed"}
    client.post("/api/soul/choose", json={"template": "seed"})
    assert client.get("/api/soul/gallery").get_json()["current"]["template"] == "seed"


def test_the_chosen_soul_rides_the_next_prompt(body):
    _, memory, client = body
    client.post("/api/soul/choose", json={"template": "galadriel"})
    text = memory.build_stable_text()
    assert "Galadriel" in text and "I grew this soul" not in text


def test_none_archives_the_grown_soul_and_adds_nothing_to_the_prompt(body):
    root, memory, client = body
    d = client.post("/api/soul/choose", json={"template": "none"}).get_json()
    assert _soul(root) == "" and d["current"]["template"] == "none" and d["current"]["tokens"] == 0
    assert d["archived"] and (root / "soul_archive" / d["archived"]).read_text(encoding="utf-8") == GROWN
    assert [lid for lid, _ in memory._stable_parts()].count("soul") == 0


# ── shipping ─────────────────────────────────────────────────────────────────

def test_the_stock_souls_are_never_seeded_into_the_users_config(tmp_path):
    sys.path.insert(0, str(ROOT / "packaging" / "common"))
    from body_launch import seed_default_config
    res = tmp_path / "res"
    (res / "config" / "soul_templates").mkdir(parents=True)
    (res / "config" / "SOUL.md").write_text("seed", encoding="utf-8")
    (res / "config" / "soul_templates" / "x.md").write_text("x", encoding="utf-8")
    (res / "config" / "soul_templates" / "index.json").write_text("[]", encoding="utf-8")
    data = tmp_path / "data"
    seed_default_config(data, res)
    assert (data / "config" / "SOUL.md").is_file()
    assert not (data / "config" / "soul_templates").exists()


def test_the_index_lists_every_template_file():
    index = json.loads((TEMPLATES / "index.json").read_text(encoding="utf-8"))
    files = {e["file"] for e in index if e["file"] is not None}
    assert files == {p.name for p in TEMPLATES.glob("*.md")}


# ── the persona waiver ───────────────────────────────────────────────────────

def test_the_waiver_is_unsigned_until_signed_and_keeps_its_first_date(body):
    root, _, client = body
    g = client.get("/api/soul/gallery").get_json()
    assert g["waiver_signed"] is None
    assert any("caching" in p for p in g["waiver_text"]) and "Brain & Drone" in g["waiver_note"]
    first = client.post("/api/soul/waiver").get_json()["waiver_signed"]
    assert first and client.get("/api/soul/gallery").get_json()["waiver_signed"] == first
    (root / "config" / "persona_waiver.json").write_text(json.dumps({"signed": first}), encoding="utf-8")
    assert client.post("/api/soul/waiver").get_json()["waiver_signed"] == first


def test_a_broken_waiver_file_reads_as_unsigned(body):
    root, _, client = body
    (root / "config" / "persona_waiver.json").write_text("not json", encoding="utf-8")
    assert client.get("/api/soul/gallery").get_json()["waiver_signed"] is None


def test_the_waiver_can_be_taken_back(body):
    root, _, client = body
    client.post("/api/soul/waiver")
    assert client.post("/api/soul/waiver", json={"on": False}).get_json() == {"waiver_signed": None}
    assert not (root / "config" / "persona_waiver.json").exists()
    assert client.get("/api/soul/gallery").get_json()["waiver_signed"] is None
