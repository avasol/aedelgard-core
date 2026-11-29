"""Wave 4 F1 acceptance tests: palace.search over-fetches before filtering retired/inactive drawers."""
from __future__ import annotations

from unittest.mock import patch

from harness import palace


def test_palace_search_overfetches_so_retired_drawers_do_not_shrink_page(tmp_path):
    """When include_stale=False and k=3, search must request more than 3 raw results
    so that dropping 3 retired/superseded drawers still yields 3 active results."""
    requested_n: list[int] = []

    def fake_search_memories(*, query, palace_path, wing=None, room=None, n_results=5, **_kw):
        requested_n.append(n_results)
        # First 3 are retired, next 3 are active
        all_rows = [
            {"id": "r1", "text": "retired 1", "wing": "w", "room": "r", "similarity": 0.99},
            {"id": "r2", "text": "retired 2", "wing": "w", "room": "r", "similarity": 0.98},
            {"id": "r3", "text": "retired 3", "wing": "w", "room": "r", "similarity": 0.97},
            {"id": "a1", "text": "active 1", "wing": "w", "room": "r", "similarity": 0.96},
            {"id": "a2", "text": "active 2", "wing": "w", "room": "r", "similarity": 0.95},
            {"id": "a3", "text": "active 3", "wing": "w", "room": "r", "similarity": 0.94},
            {"id": "a4", "text": "active 4", "wing": "w", "room": "r", "similarity": 0.93},
        ]
        return {"results": all_rows[:n_results]}

    def fake_drop_inactive(drawers):
        return [d for d in drawers if str(d.get("id", "")).startswith("a")]

    with patch.object(palace, "_palace_path", return_value=str(tmp_path)), \
         patch.object(palace, "_drop_inactive", side_effect=fake_drop_inactive), \
         patch.dict("sys.modules", {"mempalace.searcher": type("M", (), {"search_memories": staticmethod(fake_search_memories)})()}):
        out = palace.search("test query", k=3, include_stale=False)

    assert requested_n and requested_n[0] > 3, f"expected over-fetch > 3, got {requested_n}"
    assert "active 1" in out
    assert "active 2" in out
    assert "active 3" in out
    assert "active 4" not in out
    assert "retired 1" not in out
