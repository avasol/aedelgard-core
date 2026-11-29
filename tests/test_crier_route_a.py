"""THE CRIER must hear Mind-only (Route A) crossings (2026-09-06).

Before: it compared whatsnew.json to the Shell's AEDELGARD_BODY_VERSION,
which a signerless Mind update never moves -> every Route A release since
v0.25.19 crossed in silence.
"""
import json
from pathlib import Path

import harness.crier as crier


def _setup(tmp_path, monkeypatch, mind_version, notes_version, shell_version="0.25.29"):
    data = tmp_path / "data"
    cfg = data / "config"
    cfg.mkdir(parents=True)
    (data / "mind").mkdir()
    (data / "mind" / ".version").write_text(mind_version, encoding="utf-8")
    notes = tmp_path / "whatsnew.json"
    notes.write_text(json.dumps({"version": notes_version, "name": "T", "lines": ["a", "b"]}))
    monkeypatch.setattr(crier, "_notes_path", lambda: notes)
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", shell_version)
    return cfg, tmp_path / "memory"


def test_running_version_prefers_mind(tmp_path, monkeypatch):
    cfg, _ = _setup(tmp_path, monkeypatch, "0.25.33-mind", "0.25.33-mind")
    assert crier.running_version(cfg) == "0.25.33-mind"


def test_route_a_crossing_is_announced_once(tmp_path, monkeypatch):
    cfg, mem = _setup(tmp_path, monkeypatch, "0.25.33-mind", "0.25.33-mind")
    assert crier.cry(cfg, mem) is True
    day = next(Path(mem).glob("*.md")).read_text()
    assert "Body now runs v0.25.33-mind." in day and "a; b" not in day  # QUIET WINDOW
    assert crier.pending(cfg)["toast_pending"] is False
    assert crier.cry(cfg, mem) is False  # spoke once


def test_notes_drift_stays_honestly_silent(tmp_path, monkeypatch):
    cfg, mem = _setup(tmp_path, monkeypatch, "0.25.33-mind", "0.25.19")
    assert crier.cry(cfg, mem) is False
    assert crier.pending(cfg)["toast_pending"] is False


def test_shell_fallback_when_no_mind_version(tmp_path, monkeypatch):
    cfg, _ = _setup(tmp_path, monkeypatch, "0.25.33-mind", "0.25.29")
    (Path(cfg).parent / "mind" / ".version").unlink()
    assert crier.running_version(cfg) == "0.25.29"


def test_notes_in_mind_dir_recognized_over_frozen_meipass(tmp_path, monkeypatch):
    """The 2026-09-11 fix: in a packaged MSIX, sys._MEIPASS holds the frozen
    version 0.25.29, but Route A extracted the new notes into <data>/mind/whatsnew.json.
    Crier must inspect <data>/mind/whatsnew.json so toast_pending is True."""
    data = tmp_path / "data"
    cfg = data / "config"
    cfg.mkdir(parents=True)
    mind_dir = data / "mind"
    mind_dir.mkdir()
    (mind_dir / ".version").write_text("0.25.46-mind", encoding="utf-8")
    (mind_dir / "whatsnew.json").write_text(json.dumps({
        "version": "0.25.46-mind",
        "name": "THE KEYRING-FIRST ARCHITECTURE",
        "lines": ["Keyring-First architecture", "Sense Organs"],
    }), encoding="utf-8")

    # Simulate frozen PyInstaller MSIX directory with stale 0.25.29 notes
    frozen_dir = tmp_path / "frozen_meipass"
    (frozen_dir / "packaging" / "common").mkdir(parents=True)
    (frozen_dir / "packaging" / "common" / "whatsnew.json").write_text(json.dumps({
        "version": "0.25.29",
        "name": "STALE MSIX",
        "lines": ["Old"],
    }), encoding="utf-8")
    monkeypatch.setattr(crier.sys, "_MEIPASS", str(frozen_dir), raising=False)
    monkeypatch.setenv("AEDELGARD_BODY_VERSION", "0.25.29")

    mem = tmp_path / "memory"
    assert crier.cry(cfg, mem) is True
    p = crier.pending(cfg)
    assert p["toast_pending"] is False  # QUIET WINDOW: crossing heard, never toasted
    assert p["version"] == "0.25.46-mind"
    assert p["name"] == "THE KEYRING-FIRST ARCHITECTURE"
