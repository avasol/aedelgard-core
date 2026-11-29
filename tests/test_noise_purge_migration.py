"""THE CLEAN PAGE — one-time boot migration that purges binary noise.

Before the serializer fix, image blocks in tool results were str()'d into the
archive and mined into thousands of base64 drawers. This migration must:
  • back up the archive BEFORE rewriting it, and replace every long base64
    run with a placeholder while leaving words untouched;
  • delete exactly the noise drawers from the collection (paged reads, never
    the all-IDs get()), leaving real drawers in place;
  • write a receipt and become a no-op on the next boot.

No network, no mempalace CLI — raw chromadb against a tmp dir.
Run:
    python -m pytest tests/test_noise_purge_migration.py -q
"""

import json
import sys
import tarfile
from pathlib import Path

import pytest

chromadb = pytest.importorskip("chromadb")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import palace  # noqa: E402

NOISE = "iVBORw0KGgoAAAANSUhEUg" * 60   # > 1000 chars of base64
WORDS = "The provider seam shipped with sixteen parity tests green."


def test_scrub_archive_backs_up_then_rewrites(tmp_path):
    root = tmp_path / "archive"
    batch = root / "conversation_x_2026-01-01"
    batch.mkdir(parents=True)
    f = batch / "conversation_x_2026-01-01.md"
    f.write_text(f"## user\n\n{WORDS}\n\n### tool_result\n\n'data': '{NOISE}'\n", encoding="utf-8")

    out = palace.scrub_archive_noise(root, "20260904-0900")

    assert out["files"] == 1 and out["runs"] == 1
    text = f.read_text(encoding="utf-8")
    assert NOISE not in text and WORDS in text and "[binary omitted" in text
    backup = Path(out["backup"])
    assert backup.exists()
    with tarfile.open(backup) as tf:
        names = tf.getnames()
    assert any(n.endswith("conversation_x_2026-01-01.md") for n in names)


def test_purge_collection_deletes_only_noise(tmp_path):
    client = chromadb.PersistentClient(path=str(tmp_path / "palace"))
    col = client.get_or_create_collection("mempalace_drawers")
    col.add(ids=[f"n{i}" for i in range(5)], documents=[NOISE] * 5)
    col.add(ids=["w1", "w2"], documents=[WORDS, "Another real memory, in words."])

    out = palace.purge_collection_noise(col, page=3)  # small page → exercises paging

    assert out == {"before": 7, "after": 2, "deleted": 5}
    assert sorted(col.get()["ids"]) == ["w1", "w2"]


def test_boot_noise_purge_runs_once_and_writes_receipt(tmp_path, monkeypatch):
    data = tmp_path / "data"
    pal = data / "palace"
    arch = data / "archive" / "conversation_y_2026-01-02"
    arch.mkdir(parents=True)
    (arch / "conversation_y_2026-01-02.md").write_text(f"'data': '{NOISE}'\n{WORDS}\n", encoding="utf-8")
    client = chromadb.PersistentClient(path=str(pal))
    col = client.get_or_create_collection("mempalace_drawers")
    col.add(ids=["n1", "n2", "w1"], documents=[NOISE, NOISE, WORDS])
    monkeypatch.setattr(palace, "_palace_path", lambda: str(pal))
    monkeypatch.setattr(palace, "_archive_root", lambda: data / "archive")

    t = palace.boot_noise_purge()
    t.join(timeout=60)

    receipt = data / "noise_purge.done"
    assert receipt.exists()
    r = json.loads(receipt.read_text())
    assert r["palace"]["deleted"] == 2 and r["palace"]["after"] == 1
    assert r["archive"]["runs"] == 1
    assert sorted(col.get()["ids"]) == ["w1"]

    # Second boot: receipt present → no-op (and nothing else is backed up).
    before = sorted(p.name for p in data.iterdir())
    t2 = palace.boot_noise_purge()
    t2.join(timeout=60)
    assert sorted(p.name for p in data.iterdir()) == before
