"""Wave 5 I-062 acceptance tests: anchored split_document and code-span-aware compaction_sentinel_in."""
from __future__ import annotations

from pathlib import Path
import pytest

from harness import notarize


def test_i062_split_document_ignores_inline_and_fenced_graph_markers(tmp_path: Path):
    body = (
        "# Vault Architecture Spec\n\n"
        "Each sealed file ends with a managed `<!-- aedelgard:graph:start -->` footer.\n\n"
        "Example block:\n"
        "```markdown\n"
        "<!-- aedelgard:graph:start -->\n"
        "## Graph & Backlinks\n"
        "<!-- aedelgard:graph:end -->\n"
        "```\n\n"
        "Everything after the example must survive regraph intact.\n"
    )
    res = notarize.notarize_document(
        tmp_path,
        title="Vault Graph Spec",
        heading="general",
        kind="spec",
        body=body,
    )
    assert res["document"]["verified"] is True

    # Re-read after regraph_vault() ran inside notarize_document()
    fetched = notarize.get_notarized_document(tmp_path, "general", "vault-graph-spec")
    assert fetched is not None
    assert fetched["verified"] is True, (
        "regraph_vault() truncated body on inline/fenced GRAPH_START and broke its own seal!"
    )
    assert "Everything after the example must survive regraph intact." in fetched["body"]

    # Explicit second regraph pass must stay idempotent and verified
    notarize.regraph_vault(tmp_path)
    fetched2 = notarize.get_notarized_document(tmp_path, "general", "vault-graph-spec")
    assert fetched2 is not None
    assert fetched2["verified"] is True
    assert "Everything after the example must survive regraph intact." in fetched2["body"]


def test_i062_compaction_sentinel_in_allows_backtick_and_fenced_documentation(tmp_path: Path):
    doc_body = (
        "# Compaction Safety Audit\n\n"
        "The harness rejects bare pointer stubs such as `[NOTARIZED -> path | sha256: ...]` "
        "or `[EDIT_FILE new_str -> ...]`.\n\n"
        "```text\n"
        "[SCHEMATIC WRITTEN -> /tmp/a.svg (1234 bytes)]\n"
        "```\n\n"
        "Documenting those markers in code spans must be allowed.\n"
    )
    assert notarize.compaction_sentinel_in(doc_body) == ""

    res = notarize.notarize_document(
        tmp_path,
        title="Compaction Safety Audit",
        heading="general",
        kind="audit",
        body=doc_body,
    )
    assert res["document"]["verified"] is True


def test_i062_compaction_sentinel_in_still_rejects_bare_stubs_and_unquoted_prose():
    bare_stub = "[NOTARIZED -> notarized/general/a.md | sha256: deadbeef — use read_file]"
    prose_stub = "Here is the body:\n[EDIT_FILE new_str -> /tmp/a.py (100 chars)]\n"
    assert notarize.compaction_sentinel_in(bare_stub) == "[NOTARIZED ->"
    assert notarize.compaction_sentinel_in(prose_stub) == "[EDIT_FILE "
