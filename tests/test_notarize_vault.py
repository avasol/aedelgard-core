"""Acceptance suite for the Obsidian Notarization Vault & Deterministic Re-Grapher
engine (harness/notarize.py)."""
from __future__ import annotations

import re


def test_notarize_document_creates_obsidian_markdown_with_sha256_seal_and_heading_folder(tmp_path):
    from harness.notarize import get_notarized_document, list_vault, notarize_document

    res = notarize_document(
        tmp_path,
        title="Triad Shell Architecture",
        heading="next-ui",
        kind="spec",
        tags=["ui", "triad"],
        body="> [!note] Core Invariant\nOne outer frame across **Mind**, **Memory**, and **Knowledge**.\n",
    )
    doc = res["document"]
    assert doc["id"] == "next_ui/triad-shell-architecture"
    assert doc["heading"] == "next_ui"
    assert doc["slug"] == "triad-shell-architecture"
    assert doc["kind"] == "spec"
    assert doc["status"] == "active"
    assert len(doc["sha256"]) == 64

    md_path = tmp_path / "notarized" / "next_ui" / "triad-shell-architecture.md"
    assert md_path.is_file()
    raw = md_path.read_text(encoding="utf-8")
    assert raw.startswith("---\n")
    assert f"sha256: {doc['sha256']}" in raw
    assert "<!-- aedelgard:graph:start -->" in raw

    # Heading Map of Content (_index.md) and vault _graph.json must exist
    moc_path = tmp_path / "notarized" / "next_ui" / "_index.md"
    graph_path = tmp_path / "notarized" / "_graph.json"
    assert moc_path.is_file()
    assert "[[next_ui/triad-shell-architecture|Triad Shell Architecture]]" in moc_path.read_text(encoding="utf-8")
    assert graph_path.is_file()

    fetched = get_notarized_document(tmp_path, "next_ui", "triad-shell-architecture")
    assert fetched is not None
    assert fetched["verified"] is True
    assert fetched["sha256"] == doc["sha256"]
    assert "One outer frame" in fetched["body_markdown"]

    # Tampering with canonical body text invalidates the cryptographic seal
    tampered = raw.replace("One outer frame", "Two outer frames")
    md_path.write_text(tampered, encoding="utf-8")
    after_tamper = get_notarized_document(tmp_path, "next_ui", "triad-shell-architecture")
    assert after_tamper is not None
    assert after_tamper["verified"] is False

    vault = list_vault(tmp_path, heading="next_ui")
    assert vault["stats"]["total_docs"] == 1


def test_regraph_vault_rewires_older_documents_on_supersession_and_retroactive_mentions(tmp_path):
    from harness.notarize import get_notarized_document, list_vault, notarize_document

    # 1. Older document A mentions "Signal Bar Protocol" in prose BEFORE that document exists.
    notarize_document(
        tmp_path,
        title="Tower Skin Draft",
        heading="next-ui",
        kind="brief",
        body="Initial draft for Tower colors. Future work will connect to the Signal Bar Protocol across vessels.\n",
    )

    # 2. Cross-corridor document B ("Signal Bar Protocol") is notarized under heading "aedelgard".
    notarize_document(
        tmp_path,
        title="Signal Bar Protocol",
        heading="aedelgard",
        kind="spec",
        body="Defines the top pulse bar and links back to [[next_ui/tower-skin-draft|Tower Skin Draft]].\n",
    )

    # Older document A must now have been re-graphed automatically with backlinks & related links,
    # while keeping its canonical body SHA-256 seal verified!
    doc_a = get_notarized_document(tmp_path, "next_ui", "tower-skin-draft")
    assert doc_a is not None
    assert doc_a["verified"] is True
    assert "aedelgard/signal-bar-protocol" in doc_a["backlinks"] or "aedelgard/signal-bar-protocol" in doc_a["outgoing_links"]
    a_disk = (tmp_path / "notarized" / "next_ui" / "tower-skin-draft.md").read_text(encoding="utf-8")
    assert "[[aedelgard/signal-bar-protocol|Signal Bar Protocol]]" in a_disk

    # 3. Document C supersedes older document A ("next_ui/tower-skin-draft").
    notarize_document(
        tmp_path,
        title="Three Liveries Canon",
        heading="next-ui",
        kind="decision",
        supersedes="next_ui/tower-skin-draft",
        body="Seals Obsidian Gold, Starlight Silver, and Forest Moss as the three canonical liveries.\n",
    )

    # Older document A must now be marked status="superseded" and point forward to Three Liveries Canon,
    # with its canonical body SHA-256 seal still intact!
    doc_a_after = get_notarized_document(tmp_path, "next_ui", "tower-skin-draft")
    assert doc_a_after is not None
    assert doc_a_after["status"] == "superseded"
    assert "next_ui/three-liveries-canon" in (doc_a_after["superseded_by"] or "")
    assert doc_a_after["verified"] is True

    vault = list_vault(tmp_path, heading="all")
    assert vault["stats"]["total_docs"] == 3
    assert vault["stats"]["superseded_count"] == 1
    assert vault["stats"]["cross_corridor_edges"] >= 1
    assert len(vault["edges"]) >= 2


def test_notarize_supports_proposed_status_and_non_overwriting_same_title_supersession(tmp_path):
    from harness.notarize import get_notarized_document, notarize_document

    # 1. First document notarized with status="proposed"
    r1 = notarize_document(
        tmp_path,
        title="Daily Mission Plan",
        heading="hyperlane",
        kind="brief",
        status="proposed",
        body="Seven proposed steps awaiting sign-off.\n",
    )
    assert r1["id"] == "hyperlane/daily-mission-plan"
    assert r1["document"]["status"] == "proposed"

    # 2. Second document notarized with the SAME title and default overwrite=False:
    # must NOT clobber hyperlane/daily-mission-plan.md! Instead it mints
    # hyperlane/daily-mission-plan-v2 and automatically supersedes the v1 doc.
    r2 = notarize_document(
        tmp_path,
        title="Daily Mission Plan",
        heading="hyperlane",
        kind="brief",
        status="active",
        body="Ratified seven steps.\n",
    )
    assert r2["id"] == "hyperlane/daily-mission-plan-v2"
    assert r2["document"]["status"] == "active"
    assert r2["document"]["supersedes"] == "hyperlane/daily-mission-plan"

    v1_after = get_notarized_document(tmp_path, "hyperlane", "daily-mission-plan")
    assert v1_after is not None
    assert v1_after["status"] == "superseded"
    assert "hyperlane/daily-mission-plan-v2" in (v1_after["superseded_by"] or "")
    assert "Seven proposed steps" in v1_after["body_markdown"]
    assert v1_after["verified"] is True

    # 3. Third call with overwrite=True updates the target slug in place when explicitly requested
    r3 = notarize_document(
        tmp_path,
        title="Draft Scratchpad",
        heading="hyperlane",
        kind="note",
        status="draft",
        body="Draft v1\n",
    )
    assert r3["id"] == "hyperlane/draft-scratchpad"
    r4 = notarize_document(
        tmp_path,
        title="Draft Scratchpad",
        heading="hyperlane",
        kind="note",
        status="active",
        body="Draft finalized in place\n",
        overwrite=True,
    )
    assert r4["id"] == "hyperlane/draft-scratchpad"
    assert r4["document"]["status"] == "active"
    assert "Draft finalized in place" in r4["document"]["body_markdown"]
    assert r4["document"]["verified"] is True


def test_detached_seal_registry_detects_in_file_recomputed_sha256_tampering(tmp_path):
    from harness.notarize import body_seal, get_notarized_document, notarize_document

    res = notarize_document(
        tmp_path,
        title="Security Boundary Canon",
        heading="aedelgard",
        kind="spec",
        body="Plaintext never leaves the customer machine.\n",
    )
    doc = res["document"]
    seal_registry = tmp_path / "config" / ".notarize_seals.json"
    assert seal_registry.is_file()

    md_path = tmp_path / "notarized" / "aedelgard" / "security-boundary-canon.md"
    raw = md_path.read_text(encoding="utf-8")

    # Tamper with the body AND recompute the in-file frontmatter sha256 to match the forged body!
    forged_body = doc["body_markdown"].replace("never leaves", "sometimes leaves")
    forged_sha = body_seal(forged_body)
    assert forged_sha != doc["sha256"]
    forged_raw = raw.replace("never leaves", "sometimes leaves")
    forged_raw = re.sub(r"^sha256:\s*[0-9a-f]{64}$", f"sha256: {forged_sha}", forged_raw, flags=re.M)
    md_path.write_text(forged_raw, encoding="utf-8")

    # Even though the in-file sha256 matches the forged body, the detached seal registry
    # in <data_root>/config/.notarize_seals.json catches the tampering!
    fetched = get_notarized_document(tmp_path, "aedelgard", "security-boundary-canon")
    assert fetched is not None
    assert fetched["verified"] is False


def test_cli_accepts_both_title_flag_and_positional_title_plus_status(tmp_path):
    from harness.notarize import get_notarized_document, main

    # 1. Invoke CLI using --title (as shown in the playbook) and --status proposed
    rc1 = main([
        "--data-root", str(tmp_path),
        "notarize",
        "--title", "Plan via Flag",
        "--heading", "hyperlane",
        "--kind", "brief",
        "--status", "proposed",
        "--body", "Step 1 via flag.",
    ])
    assert rc1 == 0
    d1 = get_notarized_document(tmp_path, "hyperlane", "plan-via-flag")
    assert d1 is not None
    assert d1["status"] == "proposed"
    assert d1["verified"] is True

    # 2. Invoke CLI using positional title (backward compatible)
    rc2 = main([
        "--data-root", str(tmp_path),
        "notarize",
        "Plan via Positional",
        "--heading", "hyperlane",
        "--kind", "brief",
        "--body", "Step 1 via positional.",
    ])
    assert rc2 == 0
    d2 = get_notarized_document(tmp_path, "hyperlane", "plan-via-positional")
    assert d2 is not None
    assert d2["status"] == "active"
    assert d2["verified"] is True


def test_first_class_notarize_tool_seals_document_and_has_timeout_bound(tmp_path, monkeypatch):
    import asyncio
    from harness import tools
    from harness.notarize import get_notarized_document

    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path))

    # 1. Declared in TOOLS and bounded in TOOL_TIMEOUTS
    tool_names = {t["name"] for t in tools.TOOL_DEFINITIONS}
    assert "notarize" in tool_names
    assert "notarize" in tools.TOOL_TIMEOUTS
    assert 0 < tools.TOOL_TIMEOUTS["notarize"] < 900

    # 2. Direct execution seals the document into <data_root>/notarized/<heading>/<slug>.md
    out = asyncio.run(
        tools.execute_tool(
            "notarize",
            {
                "title": "Tip Compaction Architecture",
                "heading": "aedelgard",
                "kind": "spec",
                "status": "active",
                "tags": ["cache", "notarize"],
                "body": "## Design\nCompact the notarized body at the conversation tip.\n",
            },
        )
    )
    assert "Sealed Mission document" in out
    assert "notarized/aedelgard/tip-compaction-architecture.md" in out

    doc = get_notarized_document(tmp_path, "aedelgard", "tip-compaction-architecture")
    assert doc is not None
    assert doc["verified"] is True
    assert doc["sha256"] in out

    # 3. Missing/empty title returns an Error string without raising
    err_out = asyncio.run(
        tools.execute_tool("notarize", {"title": "   ", "body": "Draft body"})
    )
    assert err_out.startswith("Error:")


def test_agent_immediately_compacts_notarized_tool_use_body_at_conversation_tip(tmp_path, monkeypatch):
    import asyncio
    import copy
    from unittest.mock import AsyncMock, MagicMock
    from harness.notarize import get_notarized_document
    from test_max_tokens_recovery import _end_turn_response, _mk_agent

    monkeypatch.setenv("AEDELGARD_DATA_DIR", str(tmp_path))
    agent, _ = _mk_agent(history_len=0)
    agent.memory.memory_dir = tmp_path / "memory"
    (tmp_path / "memory").mkdir(parents=True, exist_ok=True)
    channel = "tower"
    agent.conversations[channel] = []
    agent._halted_turns, agent._turn_plans, agent.working_dir = set(), {}, None
    agent._running_turns, agent._halt_requested, agent._turn_tasks, agent._turn_children = set(), set(), {}, {}
    agent._ledger = lambda *a, **k: None

    large_body = "# Full Notarized Specification\n\n" + ("Detailed architecture paragraph. " * 250)
    assert len(large_body) > 8000

    tool_input = {
        "title": "Large Architecture Spec",
        "heading": "aedelgard",
        "kind": "spec",
        "status": "active",
        "tags": ["vault", "cache"],
        "body": large_body,
    }
    r1 = MagicMock()
    r1.stop_reason = "tool_use"
    b1 = MagicMock()
    b1.type = "tool_use"
    b1.id = "toolu_notarize_1"
    b1.name = "notarize"
    b1.input = dict(tool_input)
    b1.model_dump = lambda **k: {
        "type": "tool_use",
        "id": "toolu_notarize_1",
        "name": "notarize",
        "input": dict(tool_input),
        "thought_signature": "gem_sig_abc123",
    }
    r1.content = [b1]

    captured_second_call_messages = []

    async def _fake_complete(**kwargs):
        if len(captured_second_call_messages) == 0 and any(
            isinstance(m.get("content"), list)
            and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in m["content"])
            for m in kwargs.get("messages", [])
        ):
            captured_second_call_messages.append(copy.deepcopy(kwargs["messages"]))
            return _end_turn_response("Sealed and compacted.")
        return r1

    agent.provider = MagicMock()
    agent.provider.complete = AsyncMock(side_effect=_fake_complete)

    reply = asyncio.run(agent.respond("Notarize the spec", channel_id=channel))
    assert "Sealed and compacted." in reply

    # 1. Verify the full 8,000+ char body was written intact to the Obsidian vault on disk
    doc = get_notarized_document(tmp_path, "aedelgard", "large-architecture-spec")
    assert doc is not None
    assert doc["verified"] is True
    assert large_body.strip() in doc["body_markdown"]

    # 2. Verify that BEFORE the 2nd API call even fired, the assistant tool_use block in
    # messages[] had its input["body"] compacted to a lightweight vault pointer (< 220 chars)
    assert len(captured_second_call_messages) == 1
    second_msgs = captured_second_call_messages[0]
    assistant_tool_uses = [
        blk
        for m in second_msgs
        if m.get("role") == "assistant" and isinstance(m.get("content"), list)
        for blk in m["content"]
        if isinstance(blk, dict) and blk.get("type") == "tool_use" and blk.get("name") == "notarize"
    ]
    assert len(assistant_tool_uses) == 1
    compacted_blk = assistant_tool_uses[0]
    compacted_body = compacted_blk["input"]["body"]
    assert len(compacted_body) < 220
    assert "[NOTARIZED -> notarized/aedelgard/large-architecture-spec.md" in compacted_body
    assert doc["sha256"] in compacted_body
    # Metadata keys must be preserved
    assert compacted_blk["input"]["title"] == "Large Architecture Spec"
    assert compacted_blk["input"]["heading"] == "aedelgard"
    assert compacted_blk["input"]["kind"] == "spec"
    # thought_signature must be popped so Gemini uses skip_thought_signature_validator
    assert "thought_signature" not in compacted_blk

    # 3. Verify that if a notarize call fails (e.g. empty title -> Error), input["body"] is NOT compacted
    failed_input = {"title": "", "body": "Unsealed draft that must not be lost"}
    r_fail = MagicMock()
    r_fail.stop_reason = "tool_use"
    b_fail = MagicMock()
    b_fail.type = "tool_use"
    b_fail.id = "toolu_notarize_fail"
    b_fail.name = "notarize"
    b_fail.input = dict(failed_input)
    b_fail.model_dump = lambda **k: {
        "type": "tool_use",
        "id": "toolu_notarize_fail",
        "name": "notarize",
        "input": dict(failed_input),
    }
    r_fail.content = [b_fail]
    agent.provider.complete = AsyncMock(side_effect=[r_fail, _end_turn_response("Failed cleanly.")])
    asyncio.run(agent.respond("Try empty title", channel_id=channel))
    fail_blks = [
        blk
        for m in agent.conversations[channel]
        if m.get("role") == "assistant" and isinstance(m.get("content"), list)
        for blk in m["content"]
        if isinstance(blk, dict) and blk.get("id") == "toolu_notarize_fail"
    ]
    assert len(fail_blks) == 1
    assert fail_blks[0]["input"]["body"] == "Unsealed draft that must not be lost"

    # 4. Verify that a schematic write_file call (.svg or *schematic*.html) ALSO compacts input["content"] at the tip
    svg_path = tmp_path / "memory" / "media" / "outbox" / "pipeline_schematic.svg"
    large_svg = "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 1200 640\">" + ("<rect width=\"10\" height=\"10\"/>" * 300) + "</svg>"
    assert len(large_svg) > 8000
    wf_input = {"path": str(svg_path), "content": large_svg}
    r_wf = MagicMock()
    r_wf.stop_reason = "tool_use"
    b_wf = MagicMock()
    b_wf.type = "tool_use"
    b_wf.id = "toolu_wf_svg_1"
    b_wf.name = "write_file"
    b_wf.input = dict(wf_input)
    b_wf.model_dump = lambda **k: {
        "type": "tool_use",
        "id": "toolu_wf_svg_1",
        "name": "write_file",
        "input": dict(wf_input),
        "thought_signature": "gem_sig_svg456",
    }
    r_wf.content = [b_wf]
    agent.provider.complete = AsyncMock(side_effect=[r_wf, _end_turn_response("Schematic written.")])
    asyncio.run(agent.respond("Write schematic SVG", channel_id=channel))
    assert svg_path.is_file()
    assert svg_path.read_text(encoding="utf-8") == large_svg
    wf_blks = [
        blk
        for m in agent.conversations[channel]
        if m.get("role") == "assistant" and isinstance(m.get("content"), list)
        for blk in m["content"]
        if isinstance(blk, dict) and blk.get("id") == "toolu_wf_svg_1"
    ]
    assert len(wf_blks) == 1
    assert len(wf_blks[0]["input"]["content"]) < 240 + len(str(svg_path))    # it names the file, however deep
    assert "[SCHEMATIC WRITTEN ->" in wf_blks[0]["input"]["content"]
    assert "thought_signature" not in wf_blks[0]

