"""PROTECTED — Real-palace review fixes for 1.28.92-mind.

Covers the six issues surfaced by running /palace against the 149,041-drawer
live palace plus the two consolidated-shell CSS cleanups:
  1. Full drawer text in drawer() preserves line breaks (\\n) and strips leading
     `# Agent-filed drawer ... ---` frontmatter; 90-char previews skip frontmatter.
  2. Entered room's floating `.pl-room` label hides when `l.room === S.current`,
     and `placeLabels()` reserves the top HUD band (`q[1] < 54`).
  3. `.pl-room` label anchor sits near `pos.y + r * 0.35 + 1.5` instead of the
     `pos.y + r + 1.5` ceiling line where all large rooms collide.
  4. `fitDist(r)` uses a >= 1.0 breathing factor (e.g. 1.08) instead of 0.92.
  5. `room()` computes PCA vectors whenever `len(with_vec) >= 4`, falling back
     to `_hall_layout` only for individual drawers missing a vector.
  6. `harness/palace_map.py` patches `mempalace.miner` `_ISO_DATE_RE` and
     `_SLASH_DATE_RE` at runtime so ISO dates followed by `T`/`_` match and
     hyphenated version slugs (`release-1-28-74`) are never misparsed as slash
     dates (`1974-01-28`); `palace_map.py` also ignores implausible `content_date`
     years outside `2000..2035` in favour of `filed_at`.
  7. `tower/static/aedelgard-uniform.css` removes the duplicate `#brainPill`
     icon rule and gives `.ae-uniform-nav` `z-index: 2000` below 860px.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

chromadb = pytest.importorskip("chromadb")
np = pytest.importorskip("numpy")
miner = pytest.importorskip("mempalace.miner")

from harness import palace_map as pm  # noqa: E402


def test_miner_extract_content_date_ignores_version_slugs_and_reads_iso_timestamp_stems():
    # Simulate an unpatched frozen-shell mempalace.miner first, then verify
    # pm.patch_miner_date_regexes repairs both regexes at runtime.
    miner._ISO_DATE_RE = re.compile(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b")
    miner._SLASH_DATE_RE = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\b")
    assert hasattr(pm, "patch_miner_date_regexes")
    pm.patch_miner_date_regexes(miner)

    src = (
        "/data/archive/agent_add_2026-11-09T17-30-24_release-1-28-74-mind-prep/"
        "code_changes/2026-11-09T17-30-24_release-1-28-74-mind-prep.md"
    )
    body = (
        "# Agent-filed drawer\n"
        "- filed: 2026-11-09T17:30:24\n"
        "- wing: agent\n"
        "- room: code_changes\n"
        "- topic: release-1-28-74-mind-prep\n"
        "---\n\n"
        "Prepared release 1-28-74-mind after 1-27-67."
    )
    assert miner._extract_content_date(src, body) == "2026-11-09"

    # A file with only hyphenated version slugs must not hallucinate 1974/2067
    slug_only_src = "/data/notes/release-1-28-67-notes.md"
    slug_only_body = "Release 1-28-67 notes: upgraded from 1-27-55 to 1-28-67."
    assert miner._extract_content_date(slug_only_src, slug_only_body) is None

    # Genuine slash dates still work
    slash_body = "Notes from meeting on 11/09/2026 about the garden."
    assert miner._extract_content_date("/data/notes/meeting.md", slash_body) == "2026-11-09"


def test_palace_map_strips_agent_frontmatter_and_preserves_newlines_in_drawer_text(tmp_path):
    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    col = chromadb.PersistentClient(path=str(palace_dir)).get_or_create_collection(
        "mempalace_drawers", metadata={"hnsw:space": "cosine"}
    )
    doc = (
        "# Agent-filed drawer\n"
        "- filed: 2026-11-10T12:00:00\n"
        "- wing: agent\n"
        "- room: garden\n"
        "- hall: decisions\n"
        "---\n\n"
        "First paragraph of the memory.\n\n"
        "- Bullet one\n"
        "- Bullet two"
    )
    col.add(
        ids=["d-front"],
        embeddings=[[1.0, 0.0, 0.0, 0.0]],
        documents=[doc],
        metadatas=[{
            "wing": "agent",
            "room": "garden",
            "hall": "decisions",
            "lifecycle_status": "active",
            "filed_at": "2026-11-10T12:00:00",
        }],
    )

    r = pm.room(str(palace_dir), "agent", "garden", col=col)
    preview = r["drawers"][0]["preview"]
    assert preview.startswith("First paragraph of the memory.")
    assert "Agent-filed drawer" not in preview

    d = pm.drawer(str(palace_dir), "d-front", col=col)
    assert d is not None
    assert d["text"].startswith("First paragraph of the memory.")
    assert "Agent-filed drawer" not in d["text"]
    assert "\n\n- Bullet one\n- Bullet two" in d["text"]


def test_palace_map_room_uses_pca_when_at_least_four_drawers_have_vectors(tmp_path):
    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    col = chromadb.PersistentClient(path=str(palace_dir)).get_or_create_collection(
        "mempalace_drawers", metadata={"hnsw:space": "cosine"}
    )
    rng = np.random.default_rng(7)
    ids = [f"g-{i}" for i in range(6)]
    embs = [rng.normal(size=8).tolist() for _ in range(6)]
    col.add(
        ids=ids,
        embeddings=embs,
        documents=[f"Memory {i} in the garden." for i in range(6)],
        metadatas=[{
            "wing": "agent",
            "room": "garden",
            "hall": "projects",
            "lifecycle_status": "active",
            "filed_at": "2026-11-10T12:00:00",
        } for _ in range(6)],
    )

    class PartialVecCol:
        """Simulates one drawer missing from the vector read while 5 succeed."""
        def get(self, ids=None, include=None):
            got = col.get(ids=ids, include=include)
            keep_ids = [did for did in got["ids"] if did != "g-5"]
            keep_embs = [
                emb for did, emb in zip(got["ids"], got["embeddings"]) if did != "g-5"
            ]
            return {"ids": keep_ids, "embeddings": keep_embs}

    r = pm.room(str(palace_dir), "agent", "garden", col=PartialVecCol())
    assert r["layout"] == "vectors"
    assert r["shown"] == 6
    for d in r["drawers"]:
        assert len(d["p"]) == 3
        assert sum(v * v for v in d["p"]) <= 1.01


def test_palace_map_ignores_implausible_content_date_outliers(tmp_path):
    palace_dir = tmp_path / "palace"
    palace_dir.mkdir()
    col = chromadb.PersistentClient(path=str(palace_dir)).get_or_create_collection(
        "mempalace_drawers", metadata={"hnsw:space": "cosine"}
    )
    col.add(
        ids=["out-1974", "out-2067", "good-2026"],
        embeddings=[[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]],
        documents=["Release 1.28.74", "Release 1.27.67", "Normal note"],
        metadatas=[
            {
                "wing": "agent",
                "room": "garden",
                "hall": "projects",
                "corridor": "next_ui",
                "lifecycle_status": "active",
                "filed_at": "2026-11-09T17:30:00",
                "content_date": "1974-01-28",
            },
            {
                "wing": "agent",
                "room": "garden",
                "hall": "projects",
                "corridor": "next_ui",
                "lifecycle_status": "active",
                "filed_at": "2026-10-11T16:11:00",
                "content_date": "2067-01-27",
            },
            {
                "wing": "agent",
                "room": "garden",
                "hall": "projects",
                "corridor": "next_ui",
                "lifecycle_status": "active",
                "filed_at": "2026-11-15T10:00:00",
                "content_date": "2026-11-14",
            },
        ],
    )

    tl = pm.timeline(str(palace_dir))
    assert tl["months"] == ["2026-10", "2026-11"]

    cors = pm.corridors(str(palace_dir))
    assert cors[0]["first"] == "2026-10-11"
    assert cors[0]["last"] == "2026-11-14"

    rm = pm.room(str(palace_dir), "agent", "garden")
    dates = {d["id"]: d["date"] for d in rm["drawers"]}
    assert dates == {
        "out-1974": "2026-11-09",
        "out-2067": "2026-10-11",
        "good-2026": "2026-11-14",
    }


def test_palace_3d_entered_room_hides_own_floating_label_and_clears_hud():
    from _palace import run as _run, settle

    def fn(page):
        settle(page)
        page.locator(".pl-room", has_text="garden").click()
        page.wait_for_function(
            "window.AedelgardPalace.state.roomByKey['agent\\u0000garden'].loaded"
        )
        settle(page)
        garden_display = page.locator(".pl-room", has_text="garden").evaluate(
            "el => getComputedStyle(el).display"
        )
        return garden_display

    garden_display, errors, _ = _run(fn)
    assert errors == []
    assert garden_display == "none"


def test_palace_3d_and_uniform_css_real_mind_guards():
    js = (ROOT / "tower" / "static" / "palace-3d.js").read_text(encoding="utf-8")
    assert "* 0.92" not in js, "fitDist must not zoom in tighter than 1.0x bounding radius"
    assert "room.r * 0.35" in js, "room labels must anchor near room.r * 0.35, not the top rim"
    assert "q[1] < 54" in js, "placeLabels must reserve the top 54px HUD band"

    css = (ROOT / "tower" / "static" / "aedelgard-uniform.css").read_text(encoding="utf-8")
    assert css.count("#brainPill .ae-ico,#thinkToggle .ae-ico") == 1
    # Amended 2026-11-20 with the owner's consent: the z-index:2000 rule belonged to
    # the retired uniform nav's mobile top bar, which no longer exists to stack.
    assert ".ae-uniform-nav" not in css


def test_palace_embedded_fills_full_widescreen_stage_without_mobile_strip():
    from _palace import run as _run, settle

    def fn(page):
        page.set_viewport_size({"width": 1440, "height": 900})
        page.goto("http://body.test/palace?embed=1")
        page.wait_for_selector("#palaceStage.pl-ready", timeout=10000)
        settle(page)
        return page.evaluate(
            """() => {
                const bodyCS = getComputedStyle(document.body);
                const stage = document.getElementById("palaceStage").getBoundingClientRect();
                const canvas = document.getElementById("palaceCanvas").getBoundingClientRect();
                const side = document.querySelector(".pl-side");
                const sideCS = getComputedStyle(side);
                const sideRect = side.getBoundingClientRect();
                return {
                    bodyPaddingLeft: bodyCS.paddingLeft,
                    stageW: stage.width,
                    stageH: stage.height,
                    canvasW: canvas.width,
                    canvasH: canvas.height,
                    sidePos: sideCS.position,
                    sideH: sideRect.height,
                    hasYExtent: typeof window.AedelgardPalace.state.yExtent === "number" && window.AedelgardPalace.state.yExtent > 0,
                };
            }"""
        )

    out, errors, _ = _run(fn)
    assert errors == []
    assert out["bodyPaddingLeft"] == "0px", f"Embedded palace body must not keep 220px sidebar padding: {out}"
    assert out["stageW"] >= 1438 and out["stageH"] >= 898, f"#palaceStage must fill 100% of widescreen viewport: {out}"
    assert out["canvasW"] >= 1438 and out["canvasH"] >= 898, f"#palaceCanvas must fill 100% of widescreen viewport: {out}"
    assert out["sidePos"] in ("fixed", "absolute"), f".pl-side on desktop should float over the stage, not carve a column: {out}"
    assert out["sideH"] < 500, f".pl-side in overview mode should be auto-height card, not 100vh wall: {out}"
    assert out["hasYExtent"] is True, "palace-3d.js must track S.yExtent separately from horizontal S.extent"

    css = (ROOT / "tower" / "static" / "aedelgard-uniform.css").read_text(encoding="utf-8")
    assert "body.ae-embedded{padding-left:0" in css.replace(" ", ""), "body.ae-embedded must zero out padding-left"
    assert "#mayaViewPalace" in css and "max-width:none" in css.replace(" ", ""), "#mayaViewPalace must not be capped at 1040px"

