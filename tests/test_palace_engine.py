"""A body never opens a palace written by a newer memory library.

Bridge for the move to upstream mempalace 3.12 (harness/palace_engine.py): a
3.12 body marks its palace with `.aedelgard_engine.json`; a body on an older
library must refuse that palace in-process, in the palace worker subprocess,
and when a mind archive carrying it is restored. A palace with no marker was
written by an older body and opens as before.
"""
import io
import json
import zipfile

import pytest

from harness import palace  # noqa: F401  (installs the guard, as the body does)
from harness import mind_sync, palace_engine, palace_worker


def _mark(palace_dir, version):
    palace_dir.mkdir(parents=True, exist_ok=True)
    (palace_dir / palace_engine.MARKER).write_text(
        json.dumps({"engine": "mempalace", "library_version": version}), encoding="utf-8")


@pytest.mark.parametrize("marker, refused", [
    ({"library_version": "99.0.0"}, True),
    ({"library_version": "3.99.1"}, True),
    ({"library_version": "3.8.0"}, False),
    ({"library_version": "1.0"}, False),
    ({"library_version": "garbage"}, False),
    ({}, False),
    (None, False),
])
def test_refusal_compares_major_and_minor(marker, refused):
    message = palace_engine.refusal(marker, ours="3.8.0")
    assert bool(message) is refused
    if refused:
        assert "Update this body" in message and "Nothing was changed" in message


def test_unreadable_marker_reads_as_none(tmp_path):
    (tmp_path / palace_engine.MARKER).write_text("{not json", encoding="utf-8")
    assert palace_engine.read_marker(tmp_path) is None
    assert palace_engine.read_marker(tmp_path / "missing") is None


def test_guard_refuses_a_newer_palace_before_chroma_touches_it(tmp_path):
    from mempalace.backends.chroma import ChromaBackend
    p = tmp_path / "palace"
    _mark(p, "99.0.0")
    with pytest.raises(palace_engine.PalaceTooNew):
        ChromaBackend.make_client(str(p))
    assert not (p / "chroma.sqlite3").exists()


def test_guard_lets_an_unmarked_palace_open(tmp_path):
    from mempalace.backends.chroma import ChromaBackend
    p = tmp_path / "palace"
    p.mkdir()
    ChromaBackend.make_client(str(p))
    assert (p / "chroma.sqlite3").exists()


def test_worker_refuses_a_newer_palace(tmp_path, capsys):
    p = tmp_path / "palace"
    _mark(p, "99.0.0")
    assert palace_worker.main({"args": ["status"], "palace": str(p)}) == 1
    assert "Update this body" in capsys.readouterr().err


def _zip(entries):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return buf.getvalue()


def test_restore_refuses_an_archive_with_a_newer_palace(tmp_path):
    root = tmp_path / "mind"
    root.mkdir()
    blob = _zip({
        "config/SOUL.md": "# soul\n",
        f"palace/{palace_engine.MARKER}": json.dumps({"library_version": "99.0.0"}),
    })
    with pytest.raises(ValueError, match="Update this body"):
        mind_sync.restore_mind_zip(root, blob)
    assert not (root / "config" / "SOUL.md").exists()


def test_restore_accepts_an_archive_with_an_older_marker(tmp_path):
    root = tmp_path / "mind"
    root.mkdir()
    blob = _zip({
        "config/SOUL.md": "# soul\n",
        f"palace/{palace_engine.MARKER}": json.dumps({"library_version": "3.8.0"}),
    })
    assert mind_sync.restore_mind_zip(root, blob) == 2
    assert (root / "palace" / palace_engine.MARKER).exists()


def test_the_marker_rides_in_the_mind_archive(tmp_path):
    root = tmp_path / "mind"
    (root / "config").mkdir(parents=True)
    (root / "config" / "SOUL.md").write_text("# soul\n", encoding="utf-8")
    _mark(root / "palace", "3.12.0")
    names = zipfile.ZipFile(io.BytesIO(mind_sync.build_mind_zip(root))).namelist()
    assert f"palace/{palace_engine.MARKER}" in names


@pytest.mark.parametrize("archive", [
    {"palace/chroma.sqlite3": "old", f"palace/{palace_engine.MARKER}": json.dumps({"library_version": "3.8.0"})},
    {"palace/chroma.sqlite3": "old"},  # overlay-era archive: no marker at all
])
def test_restore_never_downgrades_a_newer_palace(tmp_path, archive):
    """An older archive restored over a palace a newer library already wrote
    must not overwrite it (files or marker): refuse before the first write."""
    root = tmp_path / "mind"
    _mark(root / "palace", "3.12.0")
    (root / "palace" / "chroma.sqlite3").write_text("new", encoding="utf-8")
    blob = _zip({"config/SOUL.md": "# soul\n", **archive})
    with pytest.raises(ValueError, match="Nothing was changed"):
        mind_sync.restore_mind_zip(root, blob)
    assert palace_engine.read_marker(root / "palace")["library_version"] == "3.12.0"
    assert (root / "palace" / "chroma.sqlite3").read_text(encoding="utf-8") == "new"
    assert not (root / "config" / "SOUL.md").exists()


def test_restore_without_palace_files_leaves_a_newer_palace_alone(tmp_path):
    root = tmp_path / "mind"
    _mark(root / "palace", "3.12.0")
    blob = _zip({"config/SOUL.md": "# soul\n"})
    assert mind_sync.restore_mind_zip(root, blob) == 1
    assert palace_engine.read_marker(root / "palace")["library_version"] == "3.12.0"


def test_restore_same_engine_archive_over_marked_palace(tmp_path):
    ours = palace_engine.installed_version()
    root = tmp_path / "mind"
    _mark(root / "palace", ours)
    blob = _zip({f"palace/{palace_engine.MARKER}": json.dumps({"library_version": ours})})
    assert mind_sync.restore_mind_zip(root, blob) == 1
    assert palace_engine.restore_refusal({"library_version": "3.12.4"},
                                         {"library_version": "3.12.0"}) is None


def test_opening_a_palace_marks_it_with_this_library(tmp_path):
    """A body records itself as the palace's last writer on every open, so a
    body on an older library (the bridge) refuses it from then on."""
    from harness import palace_io
    palace_io.install_chroma_lock()
    from mempalace.backends.chroma import ChromaBackend
    p = tmp_path / "palace"
    p.mkdir()
    ChromaBackend._prepare_palace_for_open(str(p))
    m = palace_engine.read_marker(p)
    assert m["library_version"] == palace_engine.installed_version()
    assert m["embedding_model"] == "minilm"
    assert palace_engine.refusal(m, ours="3.8.0") or palace_engine.installed_version().startswith("3.8")


def test_mark_never_raises_and_skips_a_missing_dir(tmp_path):
    palace_engine.mark(tmp_path / "nope")
    assert not (tmp_path / "nope").exists()
