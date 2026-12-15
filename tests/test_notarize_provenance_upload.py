"""Provenance on every notarized note, and Markdown uploads that notarize
themselves (harness/notarize_upload.py, POST /api/notarize/upload)."""
from __future__ import annotations

import io

from _prompt_body import make_tower

from harness import notarize


def _upload(client, files, heading=""):
    data = {"files": [(io.BytesIO(body), name) for name, body in files]}
    if heading:
        data["heading"] = heading
    return client.post("/api/notarize/upload", data=data, content_type="multipart/form-data")


def test_provenance_is_recorded_and_sealed_for_mind_operator_and_api(tmp_path):
    tool = notarize.execute_notarize_tool({"title": "Mind Note", "body": "From the mind."}, tmp_path)
    assert tool.startswith("Sealed Mission document")
    doc = notarize.get_notarized_document(tmp_path, "general/mind-note")
    assert doc["by"] == "mind" and doc["source"] is None
    assert "· by mind ·" in doc["body"].splitlines()[1]

    _, _, client = make_tower(traced=0)
    mine = client.post("/api/notarize", json={"title": "Mine", "body": "x", "by": "operator"}).get_json()
    other = client.post("/api/notarize", json={"title": "Script", "body": "x", "by": "mind"}).get_json()
    assert mine["document"]["by"] == "operator"
    assert other["document"]["by"] == "api"  # a caller cannot claim to be the mind


def test_old_notes_without_provenance_read_as_not_recorded(tmp_path):
    notarize.notarize_document(tmp_path, "Old", body="before provenance")
    doc = notarize.get_notarized_document(tmp_path, "general/old")
    assert doc["by"] is None and doc["verified"] is True


def test_upload_seals_each_markdown_file_with_its_name_and_keeps_frontmatter():
    root, _, client = make_tower(traced=0)
    files = [
        ("vault/Daily/Plan A.md", b"---\ntags: [x]\naliases: [pa]\n---\n# Plan A\nSee [[Plan B]].\n"),
        ("vault/Plan B.md", b"Plain note."),
        ("vault/.obsidian/workspace.md", b"ignored"),
        ("vault/image.png", b"\x89PNG"),
        ("vault/empty.md", b"   "),
    ]
    j = _upload(client, files, heading="research").get_json()
    assert j["ok"] is True and j["heading"] == "research"
    assert [s["id"] for s in j["sealed"]] == ["research/plan-a", "research/plan-b"]
    assert {s["file"] for s in j["skipped"]} == {
        "vault/.obsidian/workspace.md", "vault/image.png", "vault/empty.md"}

    a = client.get("/api/notarize/doc?id=research/plan-a").get_json()
    assert a["by"] == "upload" and a["source"] == "vault/Daily/Plan A.md"
    assert a["verified"] is True
    assert "```yaml\ntags: [x]\naliases: [pa]\n```" in a["body"]
    assert "upload" in a["tags"]
    assert "research/plan-b" in a["outgoing_links"]  # Obsidian [[Plan B]] resolves


def test_reupload_of_an_unchanged_file_does_not_mint_a_duplicate():
    _, _, client = make_tower(traced=0)
    _upload(client, [("n.md", b"same text")])
    again = _upload(client, [("n.md", b"same text")]).get_json()
    assert again["sealed"] == [] and again["unchanged"] == [{"file": "n.md"}]
    changed = _upload(client, [("n.md", b"new text")]).get_json()
    assert changed["sealed"][0]["id"].endswith("/n-v2")
    old = client.get("/api/notarize/doc?id=" + changed["sealed"][0]["id"].replace("-v2", "")).get_json()
    assert old["status"] == "superseded"


def test_upload_without_files_is_a_400_and_sentinel_bodies_are_refused():
    _, _, client = make_tower(traced=0)
    assert client.post("/api/notarize/upload", data={}, content_type="multipart/form-data").status_code == 400
    j = _upload(client, [("p.md", b"[NOTARIZED -> notarized/x/y.md | sha256: ab]")]).get_json()
    assert j["sealed"] == [] and "compaction sentinel" in j["skipped"][0]["reason"]
