"""THE TRUE NAME (v0.21.2) — the body's env family is AEDELGARD_*, and the
legacy config-file vision is gone (the compass corridor is the heading).

2026-07-15: "GALADRIEL_DOTENV shouldn't have to remain. 2 lines
of code fixes that legacy upon startup." — heal_legacy_env() is those two
lines. Old installs exporting GALADRIEL_* keep working; the code reads only
the true names.
"""

import logging
import os
import pathlib
import re

from harness.stdio_guard import heal_legacy_env
import _tower_source

ROOT = pathlib.Path(__file__).resolve().parents[1]


class TestHealLegacyEnv:
    def test_legacy_var_is_mirrored(self, monkeypatch):
        monkeypatch.setenv("GALADRIEL_DOTENV", "/tmp/legacy/.env")
        monkeypatch.delenv("AEDELGARD_DOTENV", raising=False)
        heal_legacy_env()
        assert os.environ["AEDELGARD_DOTENV"] == "/tmp/legacy/.env"

    def test_true_name_wins_when_both_set(self, monkeypatch):
        monkeypatch.setenv("GALADRIEL_DOTENV", "/tmp/legacy/.env")
        monkeypatch.setenv("AEDELGARD_DOTENV", "/tmp/true/.env")
        heal_legacy_env()
        assert os.environ["AEDELGARD_DOTENV"] == "/tmp/true/.env"

    def test_whole_family_heals(self, monkeypatch):
        for k in ("BODY", "CONFIG_DIR", "NO_PALACE", "REFLECTION"):
            monkeypatch.setenv(f"GALADRIEL_{k}", f"v-{k}")
            monkeypatch.delenv(f"AEDELGARD_{k}", raising=False)
        heal_legacy_env()
        for k in ("BODY", "CONFIG_DIR", "NO_PALACE", "REFLECTION"):
            assert os.environ[f"AEDELGARD_{k}"] == f"v-{k}"


class TestNoLegacyReaders:
    def test_no_code_reads_galadriel_env(self):
        """Only the heal itself may mention the GALADRIEL_ prefix."""
        offenders = []
        allowed = {"stdio_guard.py", "body_launch.py"}  # the two heal sites
        for sub in ("harness", "tower", "discord_bot", "packaging"):
            for py in (ROOT / sub).rglob("*.py"):
                if py.name in allowed:
                    continue
                for i, line in enumerate(py.read_text(encoding="utf-8").splitlines(), 1):
                    if re.search(r'GALADRIEL_[A-Z_]+', line):
                        offenders.append(f"{py}:{i}")
        if 'GALADRIEL_' in (ROOT / "main.py").read_text(encoding="utf-8"):
            offenders.append("main.py")
        assert not offenders, f"legacy env names remain: {offenders}"


class TestLegacyVisionTrimmed:
    def test_memory_has_no_vision_loader(self):
        from harness.memory import MemoryManager
        assert not hasattr(MemoryManager, "_load_active_vision")
        assert not hasattr(MemoryManager, "_active_project_name")

    def test_tower_has_no_vision_route(self):
        src = _tower_source.read()
        assert "/api/vision" not in src

    def test_listing_hides_the_legacy_pointer(self):
        src = _tower_source.read()
        assert 'f.name == "active_vision.txt"' in src

    def test_compass_migration_survives(self):
        """The one-time legacy adoption must remain: an old mind's
        active_vision.txt still becomes its first corridor."""
        from harness import compass
        assert hasattr(compass, "migrate_legacy_vision")
