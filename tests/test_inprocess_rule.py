"""§13.7 WHO MAY RUN IN-PROCESS — a code extension (extension.py, inside the
body's own process) may arrive from outside only when it is this mind's own
(signed with its author key) or reviewed by Aedelgard. Anyone else's code must
come as an MCP extension, which runs apart. Folders the owner places by hand
are the owner's own code and are untouched by this rule. Written first."""
import json
from pathlib import Path

import pytest

from harness import extensions as ex
from harness import ext_signing as s


def _code(root, name="tooly"):
    d = Path(root) / "extensions" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "extension.py").write_text("def register(ctx):\n    pass\n", encoding="utf-8")
    (d / "extension.json").write_text(json.dumps({
        "name": name, "version": "1.0.0", "title": "T", "description": "t", "kind": "code",
        "body_min": "0.0.0",
        "contributes": {"layers": [], "routines": [], "tools": [], "routes": [], "hooks": []},
        "keyring_slots": [], "requires": []}), encoding="utf-8")
    return d


def _mcp(root, name="handy"):
    d = Path(root) / "extensions" / name
    (d / "server").mkdir(parents=True, exist_ok=True)
    (d / "server" / "main.py").write_text("print('x')\n", encoding="utf-8")
    (d / "extension.json").write_text(json.dumps({
        "name": name, "version": "1.0.0", "title": "H", "description": "t", "kind": "mcp",
        "body_min": "0.0.0",
        "contributes": {"layers": [], "routines": [], "tools": [], "routes": [], "hooks": [],
                        "mcp": {"server": "server/main.py", "tools": {"go": {}}}},
        "keyring_slots": [], "requires": []}), encoding="utf-8")
    return d


def _review(blob, key, key_id):
    import io, zipfile
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        files = {i.filename: z.read(i) for i in z.infolist()}
    meta = json.loads(files["AEDEXT.json"])
    author_pub = meta["signatures"][0]["key"]
    meta["signatures"].append(s.sign_review(meta, author_pub, key, key_id))
    files["AEDEXT.json"] = json.dumps(meta, indent=2, sort_keys=True).encode()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in files.items():
            z.writestr(n, d)
    return buf.getvalue()


def test_unsigned_code_from_elsewhere_is_refused_with_the_reason(tmp_path):
    _code(tmp_path / "src")
    with pytest.raises(ex.ExtensionError) as e:
        ex.import_aedext(tmp_path / "dst", ex.export_aedext(tmp_path / "src", "tooly"))
    msg = str(e.value)
    assert "MCP" in msg and "inside" in msg
    assert not (tmp_path / "dst" / "extensions" / "tooly").exists()


def test_code_signed_by_a_stranger_is_refused(tmp_path):
    _code(tmp_path / "src")
    stranger = s.generate_key()
    blob = s.sign_package(ex.export_aedext(tmp_path / "src", "tooly"), stranger)
    with pytest.raises(ex.ExtensionError):
        ex.import_aedext(tmp_path / "dst", blob)


def test_code_signed_by_this_mind_is_accepted(tmp_path):
    _code(tmp_path / "src")
    own = s.author_key(ex.author_key_path(tmp_path / "dst"))
    blob = s.sign_package(ex.export_aedext(tmp_path / "src", "tooly"), own)
    ex.import_aedext(tmp_path / "dst", blob)
    rec = {r["name"]: r for r in ex.discover(tmp_path / "dst")}["tooly"]
    assert rec["state"] == "awaiting_approval"


def test_code_reviewed_by_aedelgard_is_accepted(tmp_path, monkeypatch):
    _code(tmp_path / "src")
    author = s.generate_key()
    reviewer = s.generate_key()
    monkeypatch.setattr(s, "CATALOGUE_KEYS", {"test-1": reviewer["public"]})
    blob = s.sign_package(ex.export_aedext(tmp_path / "src", "tooly"), author)
    blob = _review(blob, reviewer, "test-1")
    ex.import_aedext(tmp_path / "dst", blob)
    assert (tmp_path / "dst" / "extensions" / "tooly").exists()


def test_mcp_from_anyone_is_accepted_and_waits_for_approval(tmp_path):
    _mcp(tmp_path / "src")
    ex.import_aedext(tmp_path / "dst", ex.export_aedext(tmp_path / "src", "handy"))
    rec = {r["name"]: r for r in ex.discover(tmp_path / "dst")}["handy"]
    assert rec["state"] == "awaiting_approval"


def test_hand_placed_code_is_the_owners_business(tmp_path):
    _code(tmp_path)
    rec = {r["name"]: r for r in ex.discover(tmp_path)}["tooly"]
    assert rec["state"] == "awaiting_approval"
