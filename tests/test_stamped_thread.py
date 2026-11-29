"""THE STAMPED THREAD (v0.21.2) — write-time truth over mine-time guess.

Field observation (2026-07-15): a corridor-scoped
search couldn't say "unmined, but from THIS corridor" — journal entries
carried no corridor, and mined drawers were stamped with whatever corridor
was open at MINE time, not at write time. Three fixes, three test groups:

1. journal.append() stamps the open corridor as the entry is written.
2. _journal_fallback prefers corridor-kin entries on scoped searches.
3. Batches carry a `_corridor` manifest written at archive time;
   _stamp_corridor_for_batch honours it over the clock.
"""

import json
import pathlib

import pytest

from harness import compass, palace
from harness.journal import ConversationJournal


@pytest.fixture(autouse=True)
def temp_palace(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMPALACE_PATH", str(tmp_path / "palace"))
    yield tmp_path


# ── 1. Write-time journal stamps ─────────────────────────────────────

class TestJournalStamp:
    def test_open_corridor_is_stamped_at_write(self, tmp_path):
        compass.set_compass("gamedev", "The card game.")
        j = ConversationJournal(tmp_path / "memory")
        item = j.append("user", "how goes the fanned layout?", channel="tower")
        assert item["corridor"] == "gamedev"
        # and it landed on disk, not just in the returned dict
        on_disk = j.read_day(item["ts"][:10])
        assert on_disk[-1]["corridor"] == "gamedev"

    def test_drifting_mind_writes_unstamped(self, tmp_path):
        # no corridor set in this temp palace
        j = ConversationJournal(tmp_path / "memory")
        item = j.append("user", "hello", channel="tower")
        assert "corridor" not in item

    def test_compass_hiccup_never_breaks_the_journal(self, tmp_path, monkeypatch):
        compass.set_compass("gamedev")
        monkeypatch.setattr(compass, "current",
                            lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        j = ConversationJournal(tmp_path / "memory")
        item = j.append("user", "still alive?", channel="tower")
        assert item["content"] == "still alive?"
        assert "corridor" not in item


# ── 2. Corridor-aware federation ─────────────────────────────────────

class TestCorridorFederation:
    def _journal_with(self, tmp_path, entries):
        j = ConversationJournal(tmp_path / "memory")
        import time
        for corridor, content in entries:
            if corridor:
                compass.set_compass(corridor)
            item = j.append("user", content, channel="tower")
            # age the entry past the 5-minute echo guard
            self._age(j, item)
        palace._JOURNAL = j
        return j

    @staticmethod
    def _age(j, item):
        """Rewrite the entry's ts 10 minutes into the past (test-only)."""
        from datetime import datetime, timedelta, timezone
        day = item["ts"][:10]
        path = j.dir / f"{day}.jsonl"
        lines = path.read_text(encoding="utf-8").splitlines()
        out = []
        for ln in lines:
            d = json.loads(ln)
            if d["id"] == item["id"]:
                d["ts"] = (datetime.now(timezone.utc)
                           - timedelta(minutes=10)).isoformat()
            out.append(json.dumps(d, ensure_ascii=False))
        path.write_text("\n".join(out) + "\n", encoding="utf-8")

    def test_corridor_kin_outrank_generic_matches(self, tmp_path):
        self._journal_with(tmp_path, [
            ("other_work", "gamedev cards discussed in passing here"),
            ("gamedev", "gamedev cards: fanned layout shipped"),
        ])
        out = palace._journal_fallback("gamedev cards",
                                       corridor="gamedev", k=1)
        assert "fanned layout shipped" in out
        assert "in passing" not in out
        assert "🧭gamedev" in out

    def test_unscoped_search_unchanged(self, tmp_path):
        self._journal_with(tmp_path, [
            (None, "the quiet log trims werkzeug noise"),
        ])
        out = palace._journal_fallback("werkzeug noise trims")
        assert "quiet log" in out

    def test_scoped_search_falls_back_to_generic_when_corridor_empty(self, tmp_path):
        self._journal_with(tmp_path, [
            ("other_work", "unique pattern zebra quilt discussed"),
        ])
        out = palace._journal_fallback("zebra quilt pattern",
                                       corridor="gamedev")
        assert "zebra quilt" in out  # kin preferred, not required


# ── 3. Archive-time manifest beats mine-time clock ───────────────────

class TestCorridorManifest:
    def test_manifest_written_when_corridor_open(self, tmp_path):
        compass.set_compass("gamedev", "The card game.")
        batch = tmp_path / "batch"
        batch.mkdir()
        palace._write_corridor_manifest(batch)
        mf = json.loads((batch / "_corridor").read_text(encoding="utf-8"))
        assert mf["slug"] == "gamedev"

    def test_no_manifest_when_drifting(self, tmp_path):
        batch = tmp_path / "batch"
        batch.mkdir()
        palace._write_corridor_manifest(batch)
        assert not (batch / "_corridor").exists()

    def test_stamp_honours_manifest_over_open_corridor(self, tmp_path, monkeypatch):
        """Archived under gamedev, mined after re-aim to elsewhere:
        the drawer must carry gamedev."""
        batch = tmp_path / "batch"
        batch.mkdir()
        (batch / "_corridor").write_text(
            json.dumps({"slug": "gamedev", "name": "gamedev"}),
            encoding="utf-8")
        (batch / "work.md").write_text("the fanned layout", encoding="utf-8")
        compass.set_compass("elsewhere")  # the clock now lies

        captured = {}

        class FakeCol:
            def get(self, where=None, include=None):
                return {"ids": ["d1"], "metadatas": [{}]}
            def update(self, ids=None, metadatas=None):
                captured["ids"] = ids
                captured["metadatas"] = metadatas

        monkeypatch.setattr(palace, "_drawers_collection", lambda: FakeCol())
        n = palace._stamp_corridor_for_batch(batch)
        assert n == 1
        assert captured["metadatas"][0]["corridor"] == "gamedev"

    def test_stamp_falls_back_to_clock_without_manifest(self, tmp_path, monkeypatch):
        batch = tmp_path / "batch"
        batch.mkdir()
        (batch / "work.md").write_text("legacy batch", encoding="utf-8")
        compass.set_compass("gamedev")

        captured = {}

        class FakeCol:
            def get(self, where=None, include=None):
                return {"ids": ["d1"], "metadatas": [{}]}
            def update(self, ids=None, metadatas=None):
                captured["metadatas"] = metadatas

        monkeypatch.setattr(palace, "_drawers_collection", lambda: FakeCol())
        assert palace._stamp_corridor_for_batch(batch) == 1
        assert captured["metadatas"][0]["corridor"] == "gamedev"

    def test_manifest_is_not_minable_content(self, tmp_path):
        """The `_corridor` file must never be swept up as a drawer: the
        miner only eats *.md, and the stamper only globs *.md."""
        compass.set_compass("gamedev")
        batch = tmp_path / "batch"
        batch.mkdir()
        palace._write_corridor_manifest(batch)
        assert not list(batch.rglob("*.md"))
