"""History must be READABLE, not only kept.

The wound (2026-12-11, G3 interim erratum in avasol/aedelgard-memory-gauntlet):
`supersede_drawer` / `retire_drawer` keep the old drawer and stamp its
metadata (`lifecycle_status`, `retired_reason`, `*_at`), but no read path ever
rendered that metadata. `palace_search(include_stale=True)` returned old and
current drawers as identical plain text: no "superseded", no date, no reason.
A model asked "what was the old rule, when did it change, and why" could not
tell old from new, and `retired_reason` was write-only. In the G3 B1 sweep the
journal-off core arm answered 0/300 such questions.

The contract asserted here:
  1. With include_stale, every non-active drawer carries a visible lifecycle
     line: its status, the date it changed, and the reason when one exists.
  2. The date is the caller's `effective_date` when given (the date the change
     took effect in the world), else the wall-clock stamp of the mutation.
  3. Active drawers, and every default (non-stale) search, render exactly as
     before: no label, no extra read.
  4. supersede_drawer accepts and keeps a `reason`; both mutators accept an
     `effective_date`; the tool schemas expose them and the dispatcher passes
     them through.
"""
import asyncio
import sys
import types

from harness import palace, palace_scoped


ACTIVE = "drawer_agent_general_active0001"
RETIRED = "drawer_agent_general_retired0002"
SUPERSEDED = "drawer_agent_general_superseded03"


class _FakeCollection:
    """Batched metadata read only; records every call."""

    def __init__(self, metas):
        self._metas = metas
        self.calls = []

    def get(self, ids=None, include=None):
        self.calls.append(list(ids or []))
        return {
            "ids": [i for i in (ids or []) if i in self._metas],
            "metadatas": [self._metas[i] for i in (ids or []) if i in self._metas],
        }


def _drawer(did, text):
    return {"drawer_id": did, "text": text, "wing": "agent", "room": "general",
            "hall": "memory_system", "distance": 0.31}


_METAS = {
    ACTIVE: {"lifecycle_status": "active"},
    SUPERSEDED: {
        "lifecycle_status": "superseded",
        "lifecycle_changed_at": "2026-12-10T16:42:18",
        "superseded_at": "2026-12-10T16:42:18",
        "superseded_reason": "Key rotation due to algorithm deprecation",
        "effective_date": "2026-01-19",
    },
    RETIRED: {
        "lifecycle_status": "historical",
        "lifecycle_changed_at": "2026-12-10T16:43:00",
        "retired_at": "2026-12-10T16:43:00",
        "retired_reason": "Webhook verification deprecated after service shutdown",
    },
}

_RESULTS = [
    _drawer(SUPERSEDED, "Corridor alpha enforces TLS cert pinning using denimed_hailers."),
    _drawer(ACTIVE, "Corridor alpha updates TLS cert pinning policy to tendril-613."),
    _drawer(RETIRED, "Corridor alpha enforces webhook signature verification using clouded-287."),
]


def _install(monkeypatch, metas=_METAS, results=_RESULTS):
    def search_memories(query, palace_path, wing=None, room=None, n_results=5,
                        include_stale=False):
        return {"results": [dict(r) for r in results]}

    fake = types.ModuleType("mempalace.searcher")
    fake.search_memories = search_memories
    monkeypatch.setitem(sys.modules, "mempalace.searcher", fake)
    col = _FakeCollection(metas)
    monkeypatch.setattr(palace, "_drawers_collection", lambda: col)
    monkeypatch.setattr(palace, "_palace_path", lambda: "/nonexistent-palace")
    monkeypatch.setattr("os.path.isdir", lambda p: True)
    monkeypatch.setattr(palace, "_journal_fallback", lambda *a, **kw: "")
    return col


def _block(out: str, text: str) -> str:
    """The rendered block for the drawer whose content is `text`."""
    start = out.index(text)
    nxt = out.find("\n### ", start)
    return out[start: nxt if nxt != -1 else len(out)]


# -- 1-3: the read side ------------------------------------------------------

def test_include_stale_labels_superseded_with_effective_date_and_reason(monkeypatch):
    _install(monkeypatch)
    out = palace.search("tls pinning", include_stale=True)
    block = _block(out, "denimed_hailers")
    assert "SUPERSEDED" in block
    assert "2026-01-19" in block, "effective_date must win over the wall-clock stamp"
    assert "2026-12-10" not in block
    assert "Key rotation due to algorithm deprecation" in block


def test_include_stale_labels_retired_with_reason_and_fallback_date(monkeypatch):
    _install(monkeypatch)
    out = palace.search("webhook", include_stale=True)
    block = _block(out, "clouded-287")
    assert "RETIRED" in block
    assert "2026-12-10" in block, "without effective_date, the mutation date is shown"
    assert "Webhook verification deprecated after service shutdown" in block


def test_active_drawer_carries_no_label(monkeypatch):
    _install(monkeypatch)
    out = palace.search("tls pinning", include_stale=True)
    block = _block(out, "tendril-613")
    assert "SUPERSEDED" not in block and "RETIRED" not in block


def test_stale_page_is_read_in_one_batched_call(monkeypatch):
    col = _install(monkeypatch)
    palace.search("tls pinning", include_stale=True)
    assert len(col.calls) == 1, f"expected 1 batched read, saw {len(col.calls)}"


def test_default_search_is_unchanged(monkeypatch):
    _install(monkeypatch)
    out = palace.search("tls pinning")
    assert "denimed_hailers" not in out and "clouded-287" not in out
    assert "tendril-613" in out
    assert "SUPERSEDED" not in out and "RETIRED" not in out


def test_metadata_read_failure_keeps_stale_recall_without_labels(monkeypatch):
    class _Boom:
        def get(self, ids=None, include=None):
            raise RuntimeError("palace busy")

    _install(monkeypatch)
    monkeypatch.setattr(palace, "_drawers_collection", lambda: _Boom())
    out = palace.search("tls pinning", include_stale=True)
    assert "denimed_hailers" in out and "tendril-613" in out


def test_scoped_path_carries_lifecycle_for_stale_drawers():
    res = {
        "ids": [[SUPERSEDED, ACTIVE]],
        "documents": [["old text", "new text"]],
        "metadatas": [[{**_METAS[SUPERSEDED], "wing": "agent"}, {"lifecycle_status": "active"}]],
        "distances": [[0.2, 0.3]],
    }
    drawers = palace_scoped.collect_drawers(res, include_stale=True)
    by_text = {d["text"]: d for d in drawers}
    note = palace.lifecycle_note(by_text["old text"])
    assert "SUPERSEDED" in note and "2026-01-19" in note and "Key rotation" in note
    assert palace.lifecycle_note(by_text["new text"]) == ""


# -- 4: the write side -------------------------------------------------------

def _capture_status(monkeypatch):
    seen = {}

    def fake_set(drawer_id, status, extra=None):
        seen.update(drawer_id=drawer_id, status=status, extra=dict(extra or {}))
        return True

    class _Col:
        def get(self, ids=None, include=None):
            return {"ids": list(ids or [])}

    async def fake_add(**kw):
        return "Filed to palace: path=drawer_new"

    monkeypatch.setattr(palace, "_set_drawer_status", fake_set)
    monkeypatch.setattr(palace, "_drawers_collection", lambda: _Col())
    monkeypatch.setattr(palace, "add_drawer", fake_add)
    return seen


def test_supersede_keeps_reason_and_effective_date(monkeypatch):
    seen = _capture_status(monkeypatch)
    asyncio.run(palace.supersede_drawer(
        old_query="tls pinning", new_content="new", drawer_id=SUPERSEDED,
        reason="Key rotation", effective_date="2026-01-19"))
    assert seen["status"] == "superseded"
    assert seen["extra"]["superseded_reason"] == "Key rotation"
    assert seen["extra"]["effective_date"] == "2026-01-19"


def test_supersede_without_reason_stays_back_compatible(monkeypatch):
    seen = _capture_status(monkeypatch)
    asyncio.run(palace.supersede_drawer(
        old_query="tls pinning", new_content="new", drawer_id=SUPERSEDED))
    assert seen["status"] == "superseded"
    # _set_drawer_status drops None-valued extras, so None == "not stamped".
    assert seen["extra"].get("superseded_reason") is None
    assert seen["extra"].get("effective_date") is None


def test_retire_keeps_effective_date(monkeypatch):
    seen = _capture_status(monkeypatch)
    asyncio.run(palace.retire_drawer(
        old_query="webhook", reason="deprecated", drawer_id=RETIRED,
        effective_date="2026-01-22"))
    assert seen["status"] == "historical"
    assert seen["extra"]["retired_reason"] == "deprecated"
    assert seen["extra"]["effective_date"] == "2026-01-22"


def test_tool_schemas_expose_reason_and_effective_date():
    from harness.tools import TOOL_DEFINITIONS
    defs = {d["name"]: d["input_schema"]["properties"] for d in TOOL_DEFINITIONS}
    assert {"reason", "effective_date"} <= set(defs["palace_supersede_drawer"])
    assert "palace_retire_drawer" not in defs  # retiring = supersede without new_content


def test_dispatcher_passes_reason_and_effective_date(monkeypatch):
    from harness import tools
    calls = {}

    async def fake_supersede(**kw):
        calls["supersede"] = kw
        return "ok"

    async def fake_retire(**kw):
        calls["retire"] = kw
        return "ok"

    monkeypatch.setattr(palace, "supersede_drawer", fake_supersede)
    monkeypatch.setattr(palace, "retire_drawer", fake_retire)
    asyncio.run(tools._execute_tool_inner("palace_supersede_drawer", {
        "old_query": "q", "new_content": "n", "drawer_id": "d",
        "reason": "why", "effective_date": "2026-01-19"}))
    asyncio.run(tools._execute_tool_inner("palace_retire_drawer", {
        "old_query": "q", "reason": "why", "drawer_id": "d",
        "effective_date": "2026-01-22"}))
    assert calls["supersede"]["reason"] == "why"
    assert calls["supersede"]["effective_date"] == "2026-01-19"
    assert calls["retire"]["effective_date"] == "2026-01-22"
