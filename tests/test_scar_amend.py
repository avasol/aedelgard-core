"""Amending a scar keeps its id, date and corridor (grafts point at the id);
flag-style text is refused instead of becoming the scar."""
from __future__ import annotations

import pytest

from harness import graft, scars


@pytest.fixture
def env(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    cfg.mkdir()
    monkeypatch.setenv("AEDELGARD_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("AEDELGARD_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.delenv("AEDELGARD_SCARS_FILE", raising=False)
    monkeypatch.setattr(scars, "_current_corridor", lambda: "build")
    monkeypatch.setattr(graft, "_gather_evidence", lambda text: [])
    return tmp_path


def test_promote_refuses_flag_style_text(env):
    assert scars.promote("--trigger X --gate Y").startswith("REFUSED")
    assert scars.list_scars() == []


def test_amend_keeps_id_date_and_corridor_and_logs_the_old_text(env, monkeypatch):
    scars.promote("Before A -> check B.")
    scars.promote("--oops")  # refused, nothing written
    scars.promote("Before C -> check D.")
    before = scars.list_scars()
    monkeypatch.setattr(scars, "_current_corridor", lambda: "elsewhere")
    out = scars.amend("S001", "Before A -> check B, then C.")
    assert out.startswith("Amended S001")
    after = scars.list_scars()
    assert [s["id"] for s in after] == ["S001", "S002"]
    assert after[0] == {**before[0], "text": "Before A -> check B, then C."}
    assert after[1] == before[1]
    log = next((env / "memory").glob("*.md")).read_text(encoding="utf-8")
    assert "SCAR AMENDED [S001]: Before A -> check B. -> Before A -> check B, then C." in log


def test_amend_refuses_unknown_ids_and_flags(env):
    scars.promote("Before A -> check B.")
    assert scars.amend("S009", "x").startswith("FAILED")
    assert scars.amend("S001", "--gate x").startswith("REFUSED")
    assert scars.main(["amend", "S001", "Before", "A", "->", "check", "C."]) == 0
    assert scars.list_scars()[0]["text"] == "Before A -> check C."
