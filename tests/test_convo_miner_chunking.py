"""Red-first acceptance tests for speaker-aware conversation chunking in
``vendor/mempalace_patches/convo_miner.py``.

Root cause (found in G1 Track A LoCoMo audit, 2026-12-04):
Stock ``mempalace==3.8.0`` ``convo_miner._emit_bounded`` slices content with
``for i in range(0, len(content), chunk_size)`` — a hard 800-character
guillotine that chops words and contractions mid-token (e.g. ``"Alice: ...
I'm"`` -> chunk 1 opening with ``"'m thinking of asking her out..."``) and
strips the speaker prefix from every continuation chunk.

These tests load the ACTUAL vendored ``vendor/mempalace_patches/convo_miner.py``
(never an unpatched site-packages copy) and verify:
  1. No mid-word / mid-contraction slicing when whitespace exists.
  2. Active speaker breadcrumb is carried onto continuation chunks.
  3. Multi-speaker transcripts split cleanly and track the active speaker.
  4. Quote-marked (``>``) exchange mode also respects clean boundaries.
  5. Every emitted chunk satisfies ``1 <= len(content) <= chunk_size`` with
     zero dropped tokens.
  6. Pathological inputs (whitespace-free blobs, tiny ``chunk_size``)
     terminate cleanly without infinite loops.
  7. Build files (``Dockerfile``, ``packaging/common/aedelgard_body.spec``)
     wire the ``convo_miner.py`` overlay and preserve the ``LIVING-MEMORY``
     marker.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent
_VENDOR_CONVO = _REPO / "vendor" / "mempalace_patches" / "convo_miner.py"


def _load_vendored_convo_miner():
    """Import ``vendor/mempalace_patches/convo_miner.py`` inside the real
    ``mempalace`` package namespace so relative imports resolve identically
    to the shipped overlay (S005/S006)."""
    import mempalace  # noqa: F401  # ensure parent package is loaded

    spec = importlib.util.spec_from_file_location(
        "mempalace._vendored_convo_miner_test",
        _VENDOR_CONVO,
        submodule_search_locations=[],
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    mod.__package__ = "mempalace"
    spec.loader.exec_module(mod)
    return mod


def test_no_mid_contraction_or_mid_word_slicing_at_800_chars():
    """Reproduces the exact 800-char guillotine where ``I'm`` straddles char 800."""
    cm = _load_vendored_convo_miner()
    # Construct a single speaker turn where "I'm" straddles index 800:
    # "Alice: " (7 chars) + 792 chars of words = 799 chars, so "I'm" spans [799:802].
    filler_unit = "talking about weekend plans with friends "  # 41 chars
    body = (filler_unit * 19) + "yesterday evening! "  # 779 + 19 = 798 -> wait, tune exact
    prefix = "Alice: "
    pad_needed = 799 - len(prefix) - len(body)
    if pad_needed > 0:
        body = body + ("x" * (pad_needed - 1)) + " "
    else:
        body = body[: 798 - len(prefix)] + " "
    text = prefix + body + "I'm thinking of asking her out on a date! She left me her phone number."
    assert text[799:802] == "I'm", f"Test setup mismatch: got {text[795:806]!r}"

    chunks = cm.chunk_exchanges(text, chunk_size=800, min_chunk_size=10)
    assert len(chunks) >= 2
    for idx, ch in enumerate(chunks):
        assert 1 <= len(ch["content"]) <= 800, f"chunk {idx} exceeded 800 chars: {len(ch['content'])}"
        assert ch["chunk_index"] == idx
        assert not ch["content"].lstrip().startswith("'m "), (
            f"chunk {idx} opened mid-contraction: {ch['content'][:60]!r}"
        )

    assert any("I'm thinking of asking her out on a date!" in ch["content"] for ch in chunks), (
        f"Contraction/sentence was sliced across chunks: {[c['content'][-40:] for c in chunks]}"
    )


def test_speaker_breadcrumb_carried_onto_continuation_chunks():
    """Continuation chunks of a long speaker turn must carry the speaker prefix."""
    cm = _load_vendored_convo_miner()
    sentences = [
        f"Sentence number {i} describes the hiking trail along the northern ridge."
        for i in range(25)
    ]
    text = "Alice: " + " ".join(sentences)
    assert len(text) > 1600

    chunks = cm.chunk_exchanges(text, chunk_size=800, min_chunk_size=10)
    assert len(chunks) >= 3
    for idx, ch in enumerate(chunks):
        assert len(ch["content"]) <= 800
        assert ch["content"].startswith("Alice: "), (
            f"chunk {idx} lost speaker breadcrumb: {ch['content'][:60]!r}"
        )


def test_multi_speaker_transcript_tracks_active_speaker_and_clean_splits():
    """Multi-speaker dialogue without '>' markers splits cleanly and carries the
    active speaker's label (never the prior speaker's) on continuations."""
    cm = _load_vendored_convo_miner()
    alice_turn = "Alice: " + " ".join(
        f"I visited the botanical garden on day {i} and sketched the orchids."
        for i in range(14)
    )
    bob_turn = "Bob: " + " ".join(
        f"My pottery studio fired batch {i} with celadon glaze this morning."
        for i in range(14)
    )
    transcript = f"{alice_turn}\n{bob_turn}"
    assert len(alice_turn) > 800 and len(bob_turn) > 800

    chunks = cm.chunk_exchanges(transcript, chunk_size=800, min_chunk_size=10)
    assert len(chunks) >= 4
    for idx, ch in enumerate(chunks):
        c = ch["content"]
        assert 1 <= len(c) <= 800
        # Every chunk discussing pottery must carry Bob's speaker attribution, not Alice's.
        if "pottery studio fired batch" in c and "botanical garden" not in c:
            assert c.startswith("Bob: "), (
                f"Bob's continuation chunk misattributed or unattributed: {c[:60]!r}"
            )
        # Every chunk discussing orchids only must carry Alice's attribution.
        if "botanical garden" in c and "pottery studio" not in c:
            assert c.startswith("Alice: "), (
                f"Alice's chunk missing attribution: {c[:60]!r}"
            )


def test_quote_exchange_mode_respects_boundaries_and_max_size():
    """Transcripts with >=3 '>' markers use _chunk_by_exchange and must also
    avoid mid-word slicing when a reply exceeds chunk_size."""
    cm = _load_vendored_convo_miner()
    long_reply = " ".join(
        f"Paragraph detail {i} explains how the turbine bearing handles axial load."
        for i in range(25)
    )
    transcript = (
        "> First question about architecture?\nShort answer one.\n"
        "> Second question about bearings?\n"
        f"{long_reply}\n"
        "> Third question about testing?\nShort answer three.\n"
    )
    chunks = cm.chunk_exchanges(transcript, chunk_size=800, min_chunk_size=10)
    assert len(chunks) >= 4
    for idx, ch in enumerate(chunks):
        assert 1 <= len(ch["content"]) <= 800
        assert ch["chunk_index"] == idx
    # Every numbered detail from 0..24 must appear intact in at least one chunk.
    joined = "\n".join(ch["content"] for ch in chunks)
    for i in range(25):
        assert f"Paragraph detail {i} explains" in joined


def test_zero_dropped_tokens_on_normal_prose():
    """Splitting must never silently lose words between consecutive chunks."""
    cm = _load_vendored_convo_miner()
    words = [f"tok{i:04d}" for i in range(250)]
    text = "SpeakerA: " + " ".join(words)
    chunks = cm.chunk_exchanges(text, chunk_size=300, min_chunk_size=10)
    assert len(chunks) >= 6
    combined = " ".join(ch["content"] for ch in chunks)
    for w in words:
        assert w in combined, f"Dropped token {w} during chunking"


def test_pathological_inputs_terminate_and_respect_bounds():
    """Whitespace-free blobs and tiny chunk_size values must never infinite-loop."""
    cm = _load_vendored_convo_miner()

    # 1. Whitespace-free blob (e.g. long token / hash / base64)
    blob = "a" * 2000
    chunks = cm.chunk_exchanges(blob, chunk_size=800, min_chunk_size=10)
    assert len(chunks) == 3
    assert all(1 <= len(c["content"]) <= 800 for c in chunks)
    assert "".join(c["content"] for c in chunks) == blob

    # 2. Tiny chunk_size with speaker prefix longer than chunk_size // 4
    text = "LongSpeakerIdentifierName: hello world from a tiny budget test here."
    tiny = cm.chunk_exchanges(text, chunk_size=25, min_chunk_size=5)
    assert len(tiny) >= 3
    assert all(1 <= len(c["content"]) <= 25 for c in tiny)

    # 3. min_chunk_size floor still drops noise
    assert cm.chunk_exchanges("short", chunk_size=800, min_chunk_size=50) == []


def test_vendored_convo_miner_marker_and_build_wiring():
    """Overlay carries LIVING-MEMORY marker and is wired into Docker + PyInstaller."""
    src = _VENDOR_CONVO.read_text(encoding="utf-8")
    assert "LIVING-MEMORY" in src, (
        "vendor/mempalace_patches/convo_miner.py must carry a LIVING-MEMORY marker"
    )
    dockerfile = (_REPO / "Dockerfile").read_text(encoding="utf-8")
    assert "vendor/mempalace_patches/convo_miner.py" in dockerfile, (
        "Dockerfile must COPY and overlay vendor/mempalace_patches/convo_miner.py"
    )
    spec = (_REPO / "packaging" / "common" / "aedelgard_body.spec").read_text(encoding="utf-8")
    assert "convo_miner.py" in spec, (
        "packaging/common/aedelgard_body.spec must overlay vendor/mempalace_patches/convo_miner.py"
    )


def test_standalone_session_date_header_carried_onto_continuation_chunks():
    """Standalone session-date header (e.g. ``[date:2023-05-08]``) must be
    carried onto continuation chunks alongside the active speaker label,
    without duplicating the date on chunk 0."""
    cm = _load_vendored_convo_miner()
    sentences = [
        f"Detail {i} covers the coastal railway timetable and ferry connection."
        for i in range(26)
    ]
    transcript = "[date:2023-05-08]\nAlice: " + " ".join(sentences)
    assert len(transcript) > 1600

    chunks = cm.chunk_exchanges(transcript, chunk_size=800, min_chunk_size=10)
    assert len(chunks) >= 3
    for idx, ch in enumerate(chunks):
        c = ch["content"]
        assert 1 <= len(c) <= 800, f"chunk {idx} out of bounds: {len(c)}"
        assert ch["chunk_index"] == idx
        assert "2023-05-08" in c, f"chunk {idx} lost session date header: {c[:80]!r}"
        assert c.count("2023-05-08") == 1, f"chunk {idx} double-stamped date: {c[:80]!r}"
        if idx > 0:
            assert "Alice: " in c[:60], f"chunk {idx} lost speaker breadcrumb: {c[:80]!r}"


def test_multi_session_date_headers_update_across_paragraphs_and_formats():
    """Session-date headers in markdown/labelled formats carry across
    paragraphs and update cleanly when a newer session header appears."""
    cm = _load_vendored_convo_miner()
    s1_alice = "Alice: " + " ".join(
        f"We planted heirloom tomatoes in raised bed {i} behind the greenhouse."
        for i in range(16)
    )
    s1_bob_para = "Bob: " + " ".join(
        f"I repaired the cedar irrigation trough section {i} before sunset."
        for i in range(16)
    )
    s2_bob = "Bob: " + " ".join(
        f"Our alpine cabin roof inspection item {i} showed dry rafters."
        for i in range(16)
    )
    transcript = (
        f"## Session 1 — 2023-05-08\n{s1_alice}\n\n"
        f"{s1_bob_para}\n\n"
        f"Date: 2023-05-15\n{s2_bob}"
    )

    chunks = cm.chunk_exchanges(transcript, chunk_size=800, min_chunk_size=10)
    assert len(chunks) >= 6
    for idx, ch in enumerate(chunks):
        c = ch["content"]
        assert 1 <= len(c) <= 800
        if "raised bed" in c:
            assert "2023-05-08" in c and "2023-05-15" not in c, (
                f"Session 1 Alice chunk wrong date: {c[:80]!r}"
            )
            assert "Alice: " in c[:80], f"Session 1 Alice chunk missing speaker: {c[:80]!r}"
        if "irrigation trough" in c:
            # Second paragraph in Session 1 (no repeated header) still inherits 2023-05-08.
            assert "2023-05-08" in c and "2023-05-15" not in c, (
                f"Session 1 Bob paragraph lost inherited date: {c[:80]!r}"
            )
            assert "Bob: " in c[:80], f"Session 1 Bob chunk missing speaker: {c[:80]!r}"
        if "alpine cabin roof" in c:
            assert "2023-05-15" in c and "2023-05-08" not in c, (
                f"Session 2 chunk failed to advance date: {c[:80]!r}"
            )
            assert "Bob: " in c[:80], f"Session 2 Bob chunk missing speaker: {c[:80]!r}"


def test_inline_dated_speaker_label_not_double_stamped():
    """If the speaker label already carries a bracketed date, continuation
    chunks must not prepend the standalone session date a second time."""
    cm = _load_vendored_convo_miner()
    turn = "[2023-05-08] Bob: " + " ".join(
        f"Log entry {i} confirms the backup checksum matched on mirror node."
        for i in range(24)
    )
    transcript = f"[date:2023-05-08]\n{turn}"
    chunks = cm.chunk_exchanges(transcript, chunk_size=800, min_chunk_size=10)
    assert len(chunks) >= 3
    for idx, ch in enumerate(chunks):
        c = ch["content"]
        assert 1 <= len(c) <= 800
        if idx > 0:
            assert c.count("2023-05-08") == 1, (
                f"chunk {idx} double-stamped inline dated speaker: {c[:80]!r}"
            )
            assert "Bob: " in c[:60]


def test_date_breadcrumb_respects_tiny_budget_and_ignores_prose_dates():
    """Ordinary prose lines mentioning dates are not treated as session
    headers, and tiny chunk budgets never starve or infinite-loop."""
    cm = _load_vendored_convo_miner()

    # 1. Ordinary prose mentioning an ISO date is NOT a standalone header.
    prose = (
        "On 2023-05-08 we visited the lighthouse and talked for hours.\n"
        + " ".join(f"Followup observation {i} about the lens optics." for i in range(30))
    )
    chunks = cm.chunk_exchanges(prose, chunk_size=800, min_chunk_size=10)
    assert len(chunks) >= 2
    assert "2023-05-08" not in chunks[1]["content"], (
        f"Prose line was misclassified as a session date header: {chunks[1]['content'][:80]!r}"
    )

    # 2. Tiny chunk_size with both date header and long speaker label terminates safely.
    tiny_src = "[date:2023-05-08]\nLongSpeakerIdentifierName: hello world from a tiny budget test here."
    tiny = cm.chunk_exchanges(tiny_src, chunk_size=30, min_chunk_size=5)
    assert len(tiny) >= 3
    assert all(1 <= len(c["content"]) <= 30 for c in tiny)

