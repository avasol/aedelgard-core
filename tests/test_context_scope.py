"""CONTEXT SCOPE — a heading carries only its own reference files (2026-10-06).

The wound (twin evaluation, 2026-10-05): the body weaves EVERY config/*.md
into the cached prefix. A mind with several projects opens each turn at
~100k tokens, paying for every project's roadmap whatever it is working on.

The cure: config/context_scope.json, a manifest mapping an extra config file
to the heading(s) whose prefix should carry it:

  * a file NOT listed            -> always loaded (back-compat: no manifest,
                                    no change, byte-identical prompt)
  * a file listed with []        -> never in the prefix (disk/palace only)
  * a file listed with headings  -> loaded only while one of those headings
                                    is the open corridor (matched by
                                    compass.slug, so "Aedelgard" == "aedelgard")
  * keys starting with "_"       -> comments, ignored
  * a missing or corrupt manifest -> every extra loads (never fail closed on
                                    identity; never block prompt assembly)
"""
import json
from pathlib import Path

import pytest

from harness import compass
from harness.memory import MemoryManager


@pytest.fixture
def mind(tmp_path):
    cfg = tmp_path / "config"
    cfg.mkdir()
    (cfg / "SOUL.md").write_text("soul")
    (cfg / "ALWAYS.md").write_text("always-here")
    (cfg / "ROADMAP_alpha.md").write_text("alpha-roadmap")
    (cfg / "ROADMAP_beta.md").write_text("beta-roadmap")
    (cfg / "ARCHIVED.md").write_text("archived-notes")
    return MemoryManager(config_dir=str(cfg), memory_dir=str(tmp_path / "memory"))


def _scope(mm: MemoryManager, data) -> None:
    raw = data if isinstance(data, str) else json.dumps(data)
    (mm.config_dir / "context_scope.json").write_text(raw)


def _heading(monkeypatch, name):
    monkeypatch.setattr(compass, "current",
                        lambda: ({"name": name} if name else None))


MANIFEST = {"_comment": "ignored",
            "ROADMAP_alpha.md": ["alpha"],
            "ROADMAP_beta.md": ["beta", "Gamma Project"],
            "ARCHIVED.md": []}


def test_no_manifest_loads_everything(mind, monkeypatch):
    _heading(monkeypatch, None)
    text = mind._load_extra_context_files()
    for word in ("always-here", "alpha-roadmap", "beta-roadmap", "archived-notes"):
        assert word in text


def test_heading_loads_only_its_own_files(mind, monkeypatch):
    _scope(mind, MANIFEST)
    _heading(monkeypatch, "Alpha")
    text = mind._load_extra_context_files()
    assert "always-here" in text
    assert "alpha-roadmap" in text
    assert "beta-roadmap" not in text
    assert "archived-notes" not in text


def test_heading_matched_by_slug(mind, monkeypatch):
    _scope(mind, MANIFEST)
    _heading(monkeypatch, "gamma project")
    text = mind._load_extra_context_files()
    assert "beta-roadmap" in text and "alpha-roadmap" not in text


def test_drifting_loads_only_unscoped(mind, monkeypatch):
    _scope(mind, MANIFEST)
    _heading(monkeypatch, None)
    text = mind._load_extra_context_files()
    assert "always-here" in text
    for word in ("alpha-roadmap", "beta-roadmap", "archived-notes"):
        assert word not in text


def test_corrupt_manifest_fails_open(mind, monkeypatch):
    _scope(mind, "{not json")
    _heading(monkeypatch, "alpha")
    text = mind._load_extra_context_files()
    assert "beta-roadmap" in text and "archived-notes" in text


def test_manifest_itself_never_woven(mind, monkeypatch):
    _scope(mind, MANIFEST)
    _heading(monkeypatch, "alpha")
    assert "_comment" not in mind._load_extra_context_files()


def test_compass_failure_never_blocks_assembly(mind, monkeypatch):
    _scope(mind, MANIFEST)

    def boom():
        raise RuntimeError("corridor store unreadable")
    monkeypatch.setattr(compass, "current", boom)
    text = mind._load_extra_context_files()
    assert "always-here" in text          # treated as drifting
    assert "alpha-roadmap" not in text


def test_malformed_manifest_entries_never_break_assembly(mind, monkeypatch):
    _scope(mind, {"ROADMAP_alpha.md": ["alpha", 7, None]})
    _heading(monkeypatch, "alpha")
    assert "alpha-roadmap" in mind._load_extra_context_files()
