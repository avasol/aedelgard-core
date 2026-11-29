"""I-014 — the corridor stamp fires without aim (the two mechanical guards).

`_stamp_corridor_for_batch()` aims at *every* drawer whose `source_file` lies
inside the mined `batch_dir`. For a normal batch (one conversation, one
`agent_add`) the dir is written once and mined once, so mine-time ~= write-time
and the fallback to the open corridor is harmless. For a SHARED ACCUMULATOR —
`archive/daily_logs/`, one directory the boot gleaner and the goodnight mine
re-stage and re-mine for ever — it is not: each pass restamps the whole pile
with whatever corridor happens to be open, overwriting the true value and
keeping no history.

Two guards, both mechanical (the semantic and repair halves are the operator's):

  (a) FIRST-WRITE-WINS — a drawer that already carries a non-empty corridor is
      never restamped. History survives a re-mine.
  (b) AIM AT WHAT WAS MINED — the caller that knows which files this pass
      actually staged passes them in; the snap set is then exactly those
      drawers, not everything globbable under a shared parent.
"""

import json

import pytest

from harness import compass, palace


@pytest.fixture(autouse=True)
def temp_palace(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMPALACE_PATH", str(tmp_path / "palace"))
    yield tmp_path


class FakeCol:
    """A drawer collection that returns whatever it is told, and records writes."""

    def __init__(self, metas, ids=None):
        self._metas = metas
        self.written = None
        self.asked = None
        self._ids = ids or [f"d{i}" for i in range(len(metas))]

    def get(self, where=None, include=None):
        self.asked = where
        return {"ids": list(self._ids), "metadatas": [dict(m) for m in self._metas]}

    def update(self, ids=None, metadatas=None):
        self.written = list(metadatas)


def _batch(tmp_path, names=("work.md",)):
    b = tmp_path / "batch"
    b.mkdir()
    out = []
    for n in names:
        f = b / n
        f.write_text("content", encoding="utf-8")
        out.append(f)
    return b, out


# ── (a) first-write-wins ─────────────────────────────────────────────

class TestFirstWriteWins:
    def test_existing_corridor_is_not_overwritten(self, tmp_path, monkeypatch):
        """The wound, at its narrowest: a drawer already carries the corridor
        it was filed under. A later re-mine must not rewrite it."""
        compass.set_compass("gamedev")
        batch, _ = _batch(tmp_path)
        col = FakeCol([{"corridor": "aedelgard", "corridor_name": "aedelgard"}])
        monkeypatch.setattr(palace, "_drawers_collection", lambda: col)

        assert palace._stamp_corridor_for_batch(batch) == 0

        assert col.written is None, (
            "an existing corridor was rewritten by the one open at mine time")

    def test_unstamped_drawer_is_still_stamped(self, tmp_path, monkeypatch):
        """First-write-wins must not become never-write: a drawer with no
        corridor is exactly what the fallback is for."""
        compass.set_compass("gamedev")
        batch, _ = _batch(tmp_path)
        col = FakeCol([{}])
        monkeypatch.setattr(palace, "_drawers_collection", lambda: col)

        assert palace._stamp_corridor_for_batch(batch) == 1
        assert col.written[0]["corridor"] == "gamedev"

    def test_empty_string_corridor_counts_as_unstamped(self, tmp_path, monkeypatch):
        """An empty value is the absence of a heading, not a heading."""
        compass.set_compass("gamedev")
        batch, _ = _batch(tmp_path)
        col = FakeCol([{"corridor": ""}])
        monkeypatch.setattr(palace, "_drawers_collection", lambda: col)

        assert palace._stamp_corridor_for_batch(batch) == 1
        assert col.written[0]["corridor"] == "gamedev"

    def test_mixed_batch_writes_only_the_unstamped_half(self, tmp_path, monkeypatch):
        """The count returned is the number actually written — a caller reading
        the body log must see the aim, not the glob."""
        compass.set_compass("gamedev")
        batch, _ = _batch(tmp_path)
        col = FakeCol([{"corridor": "aedelgard"}, {}, {"corridor": "drone"}])
        monkeypatch.setattr(palace, "_drawers_collection", lambda: col)

        assert palace._stamp_corridor_for_batch(batch) == 1


# ── (b) aim at what this pass mined ──────────────────────────────────

class TestAimAtMinedFiles:
    def test_explicit_paths_narrow_the_snap_set(self, tmp_path, monkeypatch):
        """A shared accumulator holds many files; only the ones this pass
        staged may be looked up at all."""
        compass.set_compass("gamedev")
        batch, files = _batch(tmp_path, names=("a.md", "b.md", "c.md"))
        col = FakeCol([{}])
        monkeypatch.setattr(palace, "_drawers_collection", lambda: col)

        palace._stamp_corridor_for_batch(batch, paths=[files[0]])

        asked = json.dumps(col.asked)
        assert str(files[0]) in asked
        assert str(files[1]) not in asked, "a file not mined this pass was stamped"
        assert str(files[2]) not in asked

    def test_no_paths_keeps_the_legacy_glob(self, tmp_path, monkeypatch):
        """A caller with no staging knowledge (agent_add, compaction) must keep
        working exactly as before — the batch is its own write-time unit."""
        compass.set_compass("gamedev")
        batch, files = _batch(tmp_path, names=("a.md", "b.md"))
        col = FakeCol([{}])
        monkeypatch.setattr(palace, "_drawers_collection", lambda: col)

        palace._stamp_corridor_for_batch(batch)

        asked = json.dumps(col.asked)
        assert str(files[0]) in asked and str(files[1]) in asked

    def test_empty_path_list_stamps_nothing(self, tmp_path, monkeypatch):
        """A pass that staged no file has nothing to aim at — and must not
        silently fall back to the whole directory."""
        compass.set_compass("gamedev")
        batch, _ = _batch(tmp_path)
        col = FakeCol([{}])
        monkeypatch.setattr(palace, "_drawers_collection", lambda: col)

        assert palace._stamp_corridor_for_batch(batch, paths=[]) == 0
        assert col.written is None


# ── the staging half ─────────────────────────────────────────────────

class TestStageReportsWhatItStaged:
    def test_stage_reports_the_files_it_actually_copied(self, tmp_path):
        mem = tmp_path / "memory"
        mem.mkdir()
        (mem / "2026-11-03.md").write_text("day three", encoding="utf-8")
        (mem / "2026-11-04.md").write_text("day four", encoding="utf-8")
        stage = tmp_path / "stage"
        seen: list[str] = []

        palace.stage_daily_logs(mem, stage, staged_out=seen)

        assert sorted(seen) == ["2026-11-03.md", "2026-11-04.md"]

    def test_unchanged_log_is_not_reported_as_staged(self, tmp_path):
        """The second pass reports nothing: mtime+size dedup already skipped it,
        so the stamp has nothing to aim at."""
        mem = tmp_path / "memory"
        mem.mkdir()
        (mem / "2026-11-03.md").write_text("day three", encoding="utf-8")
        stage = tmp_path / "stage"
        first: list[str] = []
        second: list[str] = []
        palace.stage_daily_logs(mem, stage, staged_out=first)
        palace.stage_daily_logs(mem, stage, staged_out=second)

        assert first == ["2026-11-03.md"]
        assert second == []

    def test_staged_out_is_optional_and_the_return_is_unchanged(self, tmp_path):
        """Existing callers pass two positional args and read Path|None."""
        mem = tmp_path / "memory"
        mem.mkdir()
        (mem / "2026-11-03.md").write_text("day three", encoding="utf-8")
        got = palace.stage_daily_logs(mem, tmp_path / "stage")
        assert got is not None
        assert palace.stage_daily_logs(mem, tmp_path / "stage") is None
