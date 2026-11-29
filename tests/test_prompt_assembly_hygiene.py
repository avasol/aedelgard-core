"""Acceptance tests for prompt-assembly hygiene.

Covers:
1. Extension prompt-layer hygiene (harness/extensions.py::layers_text):
   enabled extensions with zero rendered layers emit no empty
   '# Extension — <title>' header.
2. Disk-layout deduplication (harness/memory.py::_body_disk_layout):
   when config/BODY.md is already loaded into Project Context, emit only
   the non-overlapping operational paths (Data root, Conversation journal,
   Skills, Boot/crash log + journal_find recovery note), while preserving
   the complete path list whenever BODY.md is absent or excluded by
   context_scope.json.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import extensions  # noqa: E402
from harness.memory import MemoryManager  # noqa: E402


# ── 1. Extension layers_text empty-header suppression ──────────────────────


def _install_extension(
    data_root: Path,
    name: str,
    title: str,
    layers: list[dict] | None = None,
    layer_files: dict[str, str] | None = None,
) -> None:
    ext_dir = data_root / "extensions" / name
    ext_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "name": name,
        "title": title,
        "version": "1.0.0",
        "kind": "declarative",
        "contributes": {},
    }
    if layers is not None:
        manifest["contributes"]["layers"] = layers
    (ext_dir / "extension.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    for rel, content in (layer_files or {}).items():
        target = ext_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    extensions.approve(data_root, name)


def test_layers_text_omits_enabled_extension_with_no_layers(tmp_path):
    _install_extension(tmp_path, "silent-ext", "Silent Extension", layers=[])
    assert extensions.layers_text(tmp_path) == ""


def test_layers_text_omits_extension_whose_layers_are_blank_or_other_os(tmp_path):
    body = {"os": "linux", "arch": "arm64"}
    _install_extension(
        tmp_path,
        "blank-ext",
        "Blank Extension",
        layers=[{"file": "layers/empty.md", "title": "Empty"}],
        layer_files={"layers/empty.md": "   \n\t\n"},
    )
    _install_extension(
        tmp_path,
        "win-only",
        "Windows Only",
        layers=[{"file": "layers/win.md", "title": "Win", "platforms": ["windows"]}],
        layer_files={"layers/win.md": "Windows guidance."},
    )
    _install_extension(
        tmp_path,
        "real-ext",
        "Real Extension",
        layers=[{"file": "layers/real.md", "title": "Real"}],
        layer_files={"layers/real.md": "Real guidance."},
    )
    out = extensions.layers_text(tmp_path, body=body)
    assert "# Extension — Blank Extension" not in out
    assert "# Extension — Windows Only" not in out
    assert "# Extension — Real Extension" in out
    assert "Real guidance." in out


# ── 2. Disk-layout deduplication against BODY.md ───────────────────────────


def test_disk_layout_is_compact_when_body_md_is_loaded(tmp_path):
    cfg = tmp_path / "config"
    mem = tmp_path / "memory"
    cfg.mkdir()
    mem.mkdir()
    (cfg / "SOUL.md").write_text("# Soul\n\nI am.", encoding="utf-8")
    (cfg / "BODY.md").write_text(
        "# BODY.md — This Body's Truths\n\n## The Mind's Home\n"
        f"- **Config:** {cfg}\n"
        f"- **Daily memory:** {mem}\n"
        f"- **Palace:** {tmp_path / 'palace'}\n"
        f"- **Archive:** {tmp_path / 'archive'}\n",
        encoding="utf-8",
    )
    mm = MemoryManager(config_dir=str(cfg), memory_dir=str(mem))
    layout = mm._body_disk_layout()
    assert "# This Body — where your mind lives on disk" in layout
    # Non-overlapping paths must remain present
    assert "Data root:" in layout
    assert "Conversation journal" in layout
    assert "Skills" in layout
    assert "Boot/crash log:" in layout
    assert "journal_find" in layout
    # Already covered by BODY.md — must not be duplicated
    assert "- Config (SOUL.md" not in layout
    assert "- Daily logs (" not in layout
    assert "- Memory palace (" not in layout
    assert "- Palace archive (" not in layout


def test_disk_layout_stays_complete_when_body_md_is_absent_or_excluded(tmp_path):
    cfg = tmp_path / "config"
    mem = tmp_path / "memory"
    cfg.mkdir()
    mem.mkdir()
    (cfg / "SOUL.md").write_text("# Soul\n\nI am.", encoding="utf-8")
    mm = MemoryManager(config_dir=str(cfg), memory_dir=str(mem))
    full_layout = mm._body_disk_layout()
    assert "- Config (SOUL.md" in full_layout
    assert "- Daily logs (" in full_layout
    assert "- Memory palace (" in full_layout
    assert "- Palace archive (" in full_layout
    assert "Conversation journal" in full_layout

    # If BODY.md exists on disk but is explicitly excluded by context_scope.json,
    # _body_disk_layout must still emit the full paths so nothing is lost.
    (cfg / "BODY.md").write_text("# BODY.md\n", encoding="utf-8")
    (cfg / "context_scope.json").write_text(
        json.dumps({"BODY.md": []}), encoding="utf-8"
    )
    still_full = mm._body_disk_layout()
    assert "- Config (SOUL.md" in still_full
    assert "- Memory palace (" in still_full
