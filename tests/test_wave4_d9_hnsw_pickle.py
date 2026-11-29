"""Wave 4 D9 acceptance tests: palace_hnsw_guard never falls back to raw pickle.load."""
from __future__ import annotations

import pickle
from pathlib import Path
from unittest.mock import patch

from harness import palace_hnsw_guard


class _MaliciousPayload:
    def __reduce__(self):
        return (eval, ("1 + 1",))


def test_load_pickle_id_to_label_refuses_unsafe_pickle_without_raw_fallback(tmp_path: Path):
    bad_pkl = tmp_path / "index_metadata.pickle"
    bad_pkl.write_bytes(pickle.dumps({"id_to_label": _MaliciousPayload()}))

    raw_called = []

    def spy_pickle_load(*_a, **_kw):
        raw_called.append(True)
        return {"id_to_label": {"pwned": 1}}

    with patch.object(palace_hnsw_guard.pickle, "load", side_effect=spy_pickle_load):
        result = palace_hnsw_guard._load_pickle_id_to_label(bad_pkl)

    assert not raw_called, "raw pickle.load must never be called as fallback"
    assert result is None


def test_load_pickle_id_to_label_never_calls_raw_pickle_on_safe_unpickler_error(tmp_path: Path):
    pkl = tmp_path / "index_metadata.pickle"
    pkl.write_bytes(pickle.dumps({"id_to_label": {"a": 1}}))

    import mempalace.backends.chroma as mc

    raw_called = []

    def spy_pickle_load(*_a, **_kw):
        raw_called.append(True)
        return {"id_to_label": {"a": 1}}

    with patch.object(mc._SafePersistentDataUnpickler, "load", side_effect=pickle.UnpicklingError("refused")):
        with patch.object(palace_hnsw_guard.pickle, "load", side_effect=spy_pickle_load):
            result = palace_hnsw_guard._load_pickle_id_to_label(pkl)

    assert not raw_called, "raw pickle.load must never be called as fallback"
    assert result is None
