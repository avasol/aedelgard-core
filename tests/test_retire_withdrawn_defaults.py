"""Acceptance tests (planner-written, protected): withdrawn default heading
profiles are retired from bodies that were seeded with them.

Earlier Minds shipped heading profiles in config/visions/ that must never have
shipped. seed_default_config copied them into each user's writable config, and
a Mind update never deletes user config, so they persist on installed bodies.
retire_withdrawn_defaults removes such a file ONLY when its bytes are exactly a
withdrawn shipped version (the user never touched it). It identifies files by
content hash alone: no heading names appear in the launcher.
"""
import hashlib
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "packaging" / "common"))
import body_launch as bl  # noqa: E402

A = b'{\n  "model": null,\n  "skills": ["@a", "@all"],\n  "scope": "a",\n  "bearing": "x"\n}\n'
B = b'{"scope": "b"}\n'


def _vis(tmp_path):
    v = tmp_path / "config" / "visions"
    v.mkdir(parents=True)
    return v


def test_hash_set_holds_the_three_withdrawn_versions():
    assert bl._WITHDRAWN_DEFAULT_SHA256 >= {
        "37bd82486690f27816dc43adbd5bacbaef3977c581207c02b45296b1775348bf",
        "e86a1259f0ec2261b90cf5381426f3e2e4c94c99ad48f4e9a835941e41893915",
        "85acc1be27d567a11eb22ee40b91218d3748bdb084a89b453c93ce5c40bb64a0",
    }
    # the empty-file hash must never be in the set (would delete user files)
    assert "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855" not in bl._WITHDRAWN_DEFAULT_SHA256


def test_removes_only_exact_withdrawn_bytes(tmp_path, monkeypatch):
    v = _vis(tmp_path)
    (v / "one.json").write_bytes(A)
    (v / "two.json").write_bytes(B)
    (v / "mine.json").write_bytes(A + b" ")          # user-modified: keep
    (v / "notes.md").write_bytes(A)                  # not a .json: keep
    monkeypatch.setattr(bl, "_WITHDRAWN_DEFAULT_SHA256",
                        frozenset({hashlib.sha256(A).hexdigest(), hashlib.sha256(B).hexdigest()}))
    assert bl.retire_withdrawn_defaults(tmp_path) == 2
    assert sorted(p.name for p in v.iterdir()) == ["mine.json", "notes.md"]
    assert bl.retire_withdrawn_defaults(tmp_path) == 0   # idempotent


def test_missing_dirs_and_errors_never_raise(tmp_path, monkeypatch):
    assert bl.retire_withdrawn_defaults(tmp_path / "nope") == 0
    v = _vis(tmp_path)
    (v / "one.json").write_bytes(A)
    monkeypatch.setattr(bl, "_WITHDRAWN_DEFAULT_SHA256", frozenset({hashlib.sha256(A).hexdigest()}))
    def boom(self, *a, **k):
        raise PermissionError("locked")
    monkeypatch.setattr(Path, "unlink", boom)
    assert bl.retire_withdrawn_defaults(tmp_path) == 0
    assert (v / "one.json").exists()


def test_called_right_after_seeding_and_names_nothing():
    src = (REPO / "packaging" / "common" / "body_launch.py").read_text(encoding="utf-8")
    seed = src.index("    seed_default_config(data_dir, res_root)\n")
    call = src.index("retire_withdrawn_defaults(data_dir)", seed)
    assert call - seed < 300
    low = src.lower()
    import re
    forbidden_sha256 = {
        "5ff302ae5cd6b08ef3f83244cb36625401505022006d62005257866319f392f1",
        "b054479d7b6fee09407a29dae913dd33d0100f5436ba65d01352100703c00f72",
        "bbfd1d2df344d09073a2aab31d1eda7f5efaa77578769ef5fc602fb7841011a2",
    }
    for tok in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", low):
        assert hashlib.sha256(tok.encode("utf-8")).hexdigest() not in forbidden_sha256
    assert "aedelgard.json" not in low


def test_no_default_heading_profiles_ship():
    v = REPO / "config" / "visions"
    assert not v.exists() or not list(v.glob("*.json"))
