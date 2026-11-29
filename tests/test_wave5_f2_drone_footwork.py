"""Wave 5 F2 acceptance tests: footwork pricing enforcement, model reporting, and workdir safety."""
from __future__ import annotations

from pathlib import Path
import pytest

from harness import drone_footwork as df
from harness import drone_room as dr
from harness import drone_service as ds


def test_f2_run_footwork_never_deletes_preexisting_workdir(tmp_path: Path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.py").write_text("x = 1\n", encoding="utf-8")

    home = tmp_path / "home"
    preexisting = home / "jobs" / "dup-job" / "work"
    preexisting.mkdir(parents=True)
    sentinel = preexisting / "IMPORTANT_KEEP.txt"
    sentinel.write_text("do not delete me", encoding="utf-8")

    job = {
        "id": "dup-job",
        "src": str(src),
        "question": "Check a.py",
        "max_steps": 5,
        "max_usd": 1.0,
    }
    with pytest.raises(dr.DroneRefusal):
        df.run_footwork(job, lambda _m, _t: {}, str(home))

    assert preexisting.is_dir(), "Pre-existing workdir was deleted by run_footwork finally block"
    assert sentinel.read_text(encoding="utf-8") == "do not delete me"


def test_f2_footwork_passes_pricing_and_reports_real_model_and_cost(tmp_path: Path, monkeypatch):
    src = tmp_path / "src"
    src.mkdir()
    (src / "mod.py").write_text("def hello(): return 1\n", encoding="utf-8")

    captured = {}

    def fake_run_footwork(job, chat, home_dir, price=None, **kwargs):
        captured["job"] = dict(job)
        captured["price"] = price
        return {
            "verdict": "ok",
            "model": job.get("model", "unknown"),
            "steps": 2,
            "usd": 0.0042,
            "priced": price is not None,
            "files_examined": ["mod.py"],
            "report": "Found hello().",
        }

    monkeypatch.setattr(df, "run_footwork", fake_run_footwork)
    monkeypatch.setattr(ds, "data_root", lambda: str(tmp_path / "data"))
    monkeypatch.setattr(ds, "ready", lambda: True)
    monkeypatch.setattr(ds, "_load_state", lambda: {
        "selected": {"source": "nebius", "model": "nvidia/Nemotron-3-Ultra-550b-a55b"},
        "qualified": {"model": "nvidia/Nemotron-3-Ultra-550b-a55b"},
    })
    monkeypatch.setattr(ds, "_config", {
        "key_for": lambda _slot: {"key": "test-key"},
        "transport": None,
    })
    monkeypatch.setattr(ds, "_slot_for", lambda _src: "nebius")
    monkeypatch.setattr(ds, "_catalogue_row", lambda _src, _m: {
        "input_per_m": 0.50,
        "output_per_m": 1.50,
    })
    monkeypatch.setattr(dr, "base_url_for", lambda _src, _e: "https://example.invalid/v1")
    monkeypatch.setattr(dr, "openai_chat", lambda *a, **kw: (lambda _m, _t: {}))

    out = df.footwork({"path": str(src), "question": "Where is hello?"})
    assert captured["price"] is not None, "footwork() must pass pricing into run_footwork()"
    assert captured["job"]["model"] == "nvidia/Nemotron-3-Ultra-550b-a55b"
    assert "nvidia/Nemotron-3-Ultra-550b-a55b" in out
    assert "cost: not priced" not in out
    assert "$0.0042" in out


def test_f2_run_footwork_includes_model_in_result_dict(tmp_path: Path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.py").write_text("x = 1\n", encoding="utf-8")

    def fake_chat(_msgs, _tools):
        return {
            "content": "",
            "tool_calls": [
                {"id": "1", "name": "finish", "arguments": {"answer": "done"}}
            ],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50},
        }

    job = {
        "id": "fw-model-001",
        "src": str(src),
        "model": "test-vendor/model-x",
        "question": "What is x?",
        "max_steps": 5,
        "max_usd": 1.0,
    }
    res = df.run_footwork(job, fake_chat, str(tmp_path / "home"), price=(1.0, 2.0))
    assert res["model"] == "test-vendor/model-x"
    assert res["priced"] is True
    assert res["usd"] > 0.0
