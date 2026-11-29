"""Acceptance suite for Tower's zero-prompt Notarized Vault HTTP routes
(tower/notarize_routes.py + tower/next_ui.py)."""
from __future__ import annotations

from _prompt_body import make_tower


def test_notarize_http_routes_serve_vault_doc_notarize_and_regraph_zero_prompt():
    root, _, client = make_tower(traced=0)

    r1 = client.post("/api/notarize", json={
        "title": "Prompt Anatomy Seal",
        "heading": "next-ui",
        "kind": "spec",
        "body": "Measures every layer of the system prompt.\n",
    })
    assert r1.status_code == 200
    j1 = r1.get_json()
    assert j1["ok"] is True
    assert j1["document"]["id"] == "next_ui/prompt-anatomy-seal"

    r2 = client.post("/api/notarize", json={
        "title": "Honest Doors Ledger",
        "heading": "aedelgard",
        "kind": "decision",
        "body": "Builds on [[next_ui/prompt-anatomy-seal|Prompt Anatomy Seal]] for zero-prompt inspection.\n",
    })
    assert r2.status_code == 200

    # Proposed status + non-overwriting same-title auto-versioning over HTTP
    r3 = client.post("/api/notarize", json={
        "title": "Plan for 2026-11-19",
        "heading": "hyperlane",
        "kind": "brief",
        "status": "proposed",
        "body": "Proposed seven steps.\n",
    })
    assert r3.status_code == 200
    j3 = r3.get_json()
    assert j3["document"]["id"] == "hyperlane/plan-for-2026-11-19"
    assert j3["document"]["status"] == "proposed"

    r4 = client.post("/api/notarize", json={
        "title": "Plan for 2026-11-19",
        "heading": "hyperlane",
        "kind": "brief",
        "status": "active",
        "body": "Ratified seven steps.\n",
    })
    assert r4.status_code == 200
    j4 = r4.get_json()
    assert j4["document"]["id"] == "hyperlane/plan-for-2026-11-19-v2"
    assert j4["document"]["status"] == "active"
    assert j4["document"]["supersedes"] == "hyperlane/plan-for-2026-11-19"

    rv = client.get("/api/notarize/vault?heading=all")
    assert rv.status_code == 200
    jv = rv.get_json()
    assert jv["ok"] is True
    assert jv["stats"]["total_docs"] == 4
    assert {h["slug"] for h in jv["headings"]} == {"next_ui", "aedelgard", "hyperlane"}

    rd = client.get("/api/notarize/doc?id=next_ui/prompt-anatomy-seal")
    assert rd.status_code == 200
    jd = rd.get_json()
    assert jd["verified"] is True
    assert "aedelgard/honest-doors-ledger" in jd["backlinks"]

    rd_path = client.get("/api/notarize/doc/next_ui/prompt-anatomy-seal")
    assert rd_path.status_code == 200
    assert rd_path.get_json()["id"] == "next_ui/prompt-anatomy-seal"

    rr = client.post("/api/notarize/regraph", json={})
    assert rr.status_code == 200
    assert rr.get_json()["ok"] is True
    assert (root / "notarized" / "_graph.json").is_file()
