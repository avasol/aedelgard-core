"""Wave 1 (A1) acceptance tests: collision-free media filenames on same-second writes."""

from __future__ import annotations

import base64
import json
from pathlib import Path

from harness import media


def _fake_png(tag: bytes) -> bytes:
    # Minimal PNG header + distinct payload bytes
    return b"\x89PNG\r\n\x1a\n" + tag.ljust(32, b"\x00")


def test_register_bytes_same_second_same_name_does_not_overwrite(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "_stamp", lambda: "20261122_120000")
    img_a = _fake_png(b"IMAGE_ALPHA")
    img_b = _fake_png(b"IMAGE_BETA")

    rec_a = media.register_bytes(tmp_path, img_a, "image", "image/png", "photo.png", source="test")
    rec_b = media.register_bytes(tmp_path, img_b, "image", "image/png", "photo.png", source="test")

    assert rec_a["id"] != rec_b["id"]
    assert rec_a["path"] != rec_b["path"]
    assert rec_a["name"] != rec_b["name"]

    root = tmp_path / "media"
    assert (root / rec_a["path"]).read_bytes() == img_a
    assert (root / rec_b["path"]).read_bytes() == img_b


def test_ingest_content_two_images_same_turn_preserve_distinct_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "_stamp", lambda: "20261122_120000")
    img_a = _fake_png(b"FIRST_SHOT")
    img_b = _fake_png(b"SECOND_SHOT")
    blocks = [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                     "data": base64.b64encode(img_a).decode("ascii")}},
        {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                     "data": base64.b64encode(img_b).decode("ascii")}},
    ]

    _live, _journal, ids = media.ingest_content(tmp_path, blocks, source="chat")
    assert len(ids) == 2
    assert ids[0] != ids[1]

    rec_a = media.get(tmp_path, ids[0])
    rec_b = media.get(tmp_path, ids[1])
    assert rec_a is not None and rec_b is not None
    assert rec_a["path"] != rec_b["path"]
    assert (tmp_path / "media" / rec_a["path"]).read_bytes() == img_a
    assert (tmp_path / "media" / rec_b["path"]).read_bytes() == img_b


def test_dehydrate_journal_two_images_same_second_preserve_distinct_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(media, "_stamp", lambda: "20261122_120000")
    img_a = _fake_png(b"JOURNAL_ONE")
    img_b = _fake_png(b"JOURNAL_TWO")

    jdir = tmp_path / "journal"
    jdir.mkdir()
    content = [
        {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                     "data": base64.b64encode(img_a).decode("ascii")}},
        {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                     "data": base64.b64encode(img_b).decode("ascii")}},
    ]
    entry = {"role": "user", "content": json.dumps(content)}
    (jdir / "2026-11-22.jsonl").write_text(json.dumps(entry) + "\n", encoding="utf-8")

    stats = media.dehydrate_journal(jdir, tmp_path)
    assert stats["blocks"] == 2

    rewritten = json.loads((jdir / "2026-11-22.jsonl").read_text(encoding="utf-8").strip())
    ids = rewritten["meta"]["media"]
    assert len(ids) == 2
    rec_a = media.get(tmp_path, ids[0])
    rec_b = media.get(tmp_path, ids[1])
    assert rec_a["path"] != rec_b["path"]
    assert (tmp_path / "media" / rec_a["path"]).read_bytes() == img_a
    assert (tmp_path / "media" / rec_b["path"]).read_bytes() == img_b
