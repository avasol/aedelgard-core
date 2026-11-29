"""THE QUICK SEAL — acceptance tests (written before the change).

Packing a large mind took ~3 minutes. Three causes, three cuts:
  1. memory/prompt_trace/ (prompt debug traces, a third of a large mind) rode
     the seal. They are forensics of THIS body, not the mind: excluded.
  2. Chroma's HNSW index binaries and already-compressed media were deflated
     for almost no gain: stored (ZIP_STORED).
  3. Everything else deflates at the fastest level.
The restore contract is unchanged: every packed file comes back byte-identical.
"""
import io
import sqlite3
import zipfile
from pathlib import Path

from harness import mind_sync as ms


def _mind(root: Path) -> Path:
    (root / "memory" / "prompt_trace" / "blobs").mkdir(parents=True)
    (root / "memory" / "2026-10-06.md").write_text("# log\n" * 200)
    (root / "memory" / "prompt_trace" / "2026-10-06.jsonl").write_text('{"t":1}\n' * 500)
    (root / "memory" / "prompt_trace" / "blobs" / "system_abc.txt").write_text("soul " * 500)
    seg = root / "palace" / "0b6f2c1e-uuid"
    seg.mkdir(parents=True)
    (seg / "data_level0.bin").write_bytes(bytes(range(256)) * 400)
    (seg / "link_lists.bin").write_bytes(b"\x01\x02" * 3000)
    (seg / "header.bin").write_bytes(b"\x00" * 100)
    con = sqlite3.connect(root / "palace" / "chroma.sqlite3")
    con.execute("create table t(x)")
    con.executemany("insert into t values (?)", [("row %d" % i,) for i in range(500)])
    con.commit()
    con.close()
    media = root / "memory" / "media"
    media.mkdir()
    for name in ("a.png", "b.jpg", "c.mp3", "d.zip", "e.gz", "f.webp", "g.ogg"):
        (media / name).write_bytes(b"\x89media" * 300)
    (root / "config").mkdir()
    (root / "config" / "SOUL.md").write_text("seed\n" * 100)
    return root


def _zip(root: Path) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(ms.build_mind_zip(root)))


def test_prompt_traces_do_not_ride_the_seal(tmp_path):
    names = _zip(_mind(tmp_path)).namelist()
    assert not [n for n in names if "prompt_trace" in n]
    assert "memory/2026-10-06.md" in names


def test_iter_mind_files_skips_prompt_traces(tmp_path):
    rels = [r.as_posix() for _f, r in ms.iter_mind_files(_mind(tmp_path))]
    assert not [r for r in rels if "prompt_trace" in r]
    assert "config/SOUL.md" in rels


def test_index_binaries_and_media_are_stored_not_deflated(tmp_path):
    z = _zip(_mind(tmp_path))
    stored = {i.filename for i in z.infolist() if i.compress_type == zipfile.ZIP_STORED}
    for n in ("palace/0b6f2c1e-uuid/data_level0.bin",
              "palace/0b6f2c1e-uuid/link_lists.bin",
              "palace/0b6f2c1e-uuid/header.bin"):
        assert n in stored, n
    for ext in ("png", "jpg", "mp3", "zip", "gz", "webp", "ogg"):
        assert any(s.endswith("." + ext) for s in stored), ext


def test_text_and_sqlite_still_deflate(tmp_path):
    z = _zip(_mind(tmp_path))
    by = {i.filename: i for i in z.infolist()}
    for n in ("memory/2026-10-06.md", "config/SOUL.md", "palace/chroma.sqlite3", "MANIFEST.json"):
        assert by[n].compress_type == zipfile.ZIP_DEFLATED, n
    assert by["memory/2026-10-06.md"].compress_size < by["memory/2026-10-06.md"].file_size


def test_round_trip_is_byte_identical(tmp_path):
    src = _mind(tmp_path / "src")
    blob = ms.build_mind_zip(src)
    dst = tmp_path / "dst"
    dst.mkdir()
    ms.restore_mind_zip(dst, blob)
    names = [n for n in zipfile.ZipFile(io.BytesIO(blob)).namelist() if n != "MANIFEST.json"]
    assert len(names) >= 12
    for rel in map(Path, names):
        f = src / rel
        if rel.name.endswith(".sqlite3"):
            con = sqlite3.connect(dst / rel)
            assert con.execute("select count(*) from t").fetchone()[0] == 500
            con.close()
            continue
        assert (dst / rel).read_bytes() == f.read_bytes(), rel


def test_old_zip_with_traces_restores_without_them(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("memory/2026-10-06.md", "log")
        z.writestr("memory/prompt_trace/2026-10-06.jsonl", "{}")
    dst = tmp_path / "dst"
    dst.mkdir()
    ms.restore_mind_zip(dst, buf.getvalue())
    assert (dst / "memory" / "2026-10-06.md").read_text() == "log"
    assert not (dst / "memory" / "prompt_trace").exists()


def test_manifest_file_count_matches_entries(tmp_path):
    import json
    z = _zip(_mind(tmp_path))
    man = json.loads(z.read("MANIFEST.json"))
    assert man["files"] == len([n for n in z.namelist() if n != "MANIFEST.json"])
