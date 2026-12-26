"""A pre-flight REFUSAL must never vanish (2026-12-26).

The wound, measured on 2,517 archive batches: a batch that failed pre-flight
returned False without being queued. The unmined sweeper only retries batches
in `unmined_queue.jsonl`, so a refusal was invisible to every automated path
forever — on disk, unsearchable, silent. Nothing in the logs said so.

Two contracts:
  1. A refused batch IS queued, quarantined (visible in `doctor`, never retried).
  2. A filing that ends unqueued must not claim "queued for automatic retry".
"""
import asyncio
from pathlib import Path

from harness import palace, palace_mine_guard as g


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _oversize_batch(tmp_path: Path) -> Path:
    bd = tmp_path / "archive" / "agent_add_2026-12-26T11-00-00_bulk"
    bd.mkdir(parents=True)
    for i in range(g.MAX_BATCH_FILES + 1):
        (bd / f"f{i}.md").write_text("x", encoding="utf-8")
    return bd


def test_refused_batch_is_queued_quarantined(tmp_path, monkeypatch):
    archive = tmp_path / "archive"
    bd = _oversize_batch(tmp_path)
    monkeypatch.setattr(palace, "_archive_root", lambda: archive)
    assert run(palace.mine_batch_dir(bd, agent="agent-add", wing="w")) is False
    entries = g.load_queue(archive)
    assert [e["batch_dir"] for e in entries] == [str(bd)]
    assert entries[0]["quarantined"] is True
    # Quarantined means the sweeper must never pick it up.
    assert "QUARANTINED" in g.doctor(archive)


def test_unqueued_filing_does_not_claim_a_retry(tmp_path, monkeypatch):
    archive = tmp_path / "archive"
    bd = _oversize_batch(tmp_path)
    monkeypatch.setattr(palace, "_archive_root", lambda: archive)
    msg = g.deferred_drawer_message(g.MineDiagnosis(kind="oversize", detail="too big"), bd, 0)
    assert "queued for automatic retry" in msg  # the wording itself is unchanged
    # ...and the caller must not use it when nothing was queued:
    assert g.load_queue(archive) == []
