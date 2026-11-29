"""THE TWO SHELVES (v0.21.7) — evidence-graded principle schools.

Sealed 2026-07-16 (design rule): experimentation is free — 'you want to
try out caveman? Go right ahead' — but shipped schools must say WHY they
work, with dated, model-scoped provenance. Evidenced vs experimental; the
evidence lives on the shelf, never in the working prompt.
"""
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from harness import principles  # noqa: E402
from tower.app import create_tower  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "config" / "principles"
TEMPLATE = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")


# ── the meta stamp ────────────────────────────────────────────────────────

def test_karpathy_is_evidenced_grade_b():
    meta = principles.module_meta(SEED / "coding-karpathy.md")
    assert meta["shelf"] == "evidenced" and meta["grade"] == "B"
    assert "2026-07-16" in meta["provenance"]  # undated evidence is a future lie


def test_caveman_is_experimental_and_dormant():
    meta = principles.module_meta(SEED / "coding-caveman.md")
    assert meta["shelf"] == "experimental" and meta["grade"] == "X"
    manifest = json.loads((ROOT / "config" / "principles.json").read_text())
    assert manifest["enabled"] == ["coding-karpathy"]  # play is opt-in


def test_missing_stamp_defaults_to_experimental(tmp_path):
    f = tmp_path / "mystery.md"
    f.write_text("# Mystery School\nno stamp here", encoding="utf-8")
    meta = principles.module_meta(f)
    assert meta == {"shelf": "experimental", "grade": "", "provenance": ""}


def test_defective_stamp_never_raises(tmp_path):
    f = tmp_path / "broken.md"
    f.write_text("<!-- aedelgard-school: shelf=nonsense grade= -->\n# X",
                 encoding="utf-8")
    assert principles.module_meta(f)["shelf"] == "experimental"


# ── evidence stays on the shelf, out of the prompt ───────────────────────

def test_strip_evidence_removes_stamp_and_section():
    text = ('<!-- aedelgard-school: shelf=evidenced grade=B provenance="x" -->\n'
            "# School\ndiscipline line\n\n## Evidence\nsecret why\n\n"
            "## Postscript\nkept")
    out = principles.strip_evidence(text)
    assert "discipline line" in out and "kept" in out
    assert "secret why" not in out and "aedelgard-school" not in out


def test_weave_carries_no_evidence(tmp_path):
    d = tmp_path / "principles"
    d.mkdir()
    src = (SEED / "coding-karpathy.md").read_text(encoding="utf-8")
    (d / "coding-karpathy.md").write_text(src, encoding="utf-8")
    woven = principles.weave(tmp_path)
    assert "Think Before Coding" in woven  # the discipline travels
    assert "## Evidence" not in woven and "Wei et al." not in woven
    assert "aedelgard-school" not in woven  # the stamp stays behind


def test_shipped_evidence_sections_exist():
    for name in ("coding-karpathy.md", "coding-tdd.md", "coding-caveman.md"):
        assert "## Evidence" in (SEED / name).read_text(encoding="utf-8"), name


# ── the API serves the shelf ──────────────────────────────────────────────

def test_api_exposes_shelf_grade_provenance(tmp_path):
    d = tmp_path / "principles"
    d.mkdir()
    for name in ("coding-karpathy.md", "coding-caveman.md"):
        (d / name).write_text((SEED / name).read_text(encoding="utf-8"),
                              encoding="utf-8")
    (tmp_path / "principles.json").write_text(
        json.dumps({"enabled": ["coding-karpathy"]}), encoding="utf-8")
    agent = MagicMock(conversations={})
    agent.memory.config_dir = str(tmp_path)
    c = create_tower(agent=agent, scheduler=None).test_client()
    by = {m["name"]: m for m in
          c.get("/api/soul/principles").get_json()["modules"]}
    assert by["coding-karpathy"]["shelf"] == "evidenced"
    assert by["coding-karpathy"]["grade"] == "B"
    assert by["coding-caveman"]["shelf"] == "experimental"
    assert by["coding-caveman"]["provenance"]  # hoverable truth


# ── the template shows the shelves ────────────────────────────────────────

def test_template_renders_shelf_badges():
    assert "m.shelf==='evidenced'" in TEMPLATE
    assert "[experimental" in TEMPLATE and "[evidenced" in TEMPLATE
    assert "lbl.title=m.provenance" in TEMPLATE.replace(" ", "")


def test_pane_note_names_the_two_shelves():
    assert "Two shelves:" in TEMPLATE
