"""Acceptance tests (planner-written, protected): the compass auto-navigator is GENERIC.

The navigator may only move between headings this body already knows (its own
corridor registry). Patterns come from each heading itself: its name, plus an
optional `keywords` list in config/visions/<slug>.json. No heading names,
keywords, or identifiers are hardcoded, and the navigator never proposes a new
heading on its own.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import compass_navigator as nav  # noqa: E402
from harness import compass as compass_mod  # noqa: E402


@pytest.fixture
def reg(monkeypatch):
    state = {"corridors": [], "current": None, "set": [], "pushed": []}

    monkeypatch.setattr(compass_mod, "_load", lambda: [{"name": n} for n in state["corridors"]])
    monkeypatch.setattr(compass_mod, "is_known_heading", lambda name: compass_mod.slug(name) in {compass_mod.slug(n) for n in state["corridors"]})
    monkeypatch.setattr(compass_mod, "current", lambda: state["current"])
    if hasattr(compass_mod, "current_corridor"):
        monkeypatch.setattr(compass_mod, "current_corridor", lambda: state["current"])

    def _set(name, bearing="", set_by="mind"):
        state["set"].append((name, set_by))
        state["current"] = {"name": name, "set_by": set_by}
        return state["current"]
    monkeypatch.setattr(compass_mod, "set_compass", _set)
    try:
        import tower.app as tapp
        monkeypatch.setattr(tapp, "_compass_push", lambda ev: state["pushed"].append(ev), raising=False)
    except Exception:
        pass
    return state


def _talk(*texts):
    return [{"role": "user" if i % 2 == 0 else "assistant", "content": t} for i, t in enumerate(texts)]


def _cfg(tmp_path, keywords=None):
    (tmp_path / "visions").mkdir(exist_ok=True)
    for slug, kws in (keywords or {}).items():
        (tmp_path / "visions" / f"{slug}.json").write_text(json.dumps({"keywords": kws}))
    return tmp_path


def test_no_hardcoded_headings_or_identifiers():
    src = (ROOT / "harness" / "compass_navigator.py").read_text().lower()
    assert "_vision_keywords" not in src
    import hashlib, re
    forbidden_sha256 = {
        "5ff302ae5cd6b08ef3f83244cb36625401505022006d62005257866319f392f1",
        "bbfd1d2df344d09073a2aab31d1eda7f5efaa77578769ef5fc602fb7841011a2",
        "e96f5b6a588d85ef69220e91eb52443453cc5c6422e2ae0ff7a183acc5964ae0",
    }
    for tok in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", src):
        assert hashlib.sha256(tok.encode("utf-8")).hexdigest() not in forbidden_sha256
    for bad in ("persona", "dracula", "figma"):
        assert bad not in src, bad


def test_no_client_profile_ships():
    import hashlib, re
    v_dir = ROOT / "config" / "visions"
    assert not v_dir.exists() or not list(v_dir.glob("*.json"))
    cp_src = (ROOT / "harness" / "compass_profile.py").read_text().lower()
    for tok in re.findall(r"[a-z0-9]+", cp_src):
        assert hashlib.sha256(tok.encode("utf-8")).hexdigest() != "5ff302ae5cd6b08ef3f83244cb36625401505022006d62005257866319f392f1"


def test_shifts_between_known_headings_on_clear_evidence(reg, tmp_path):
    reg["corridors"] = ["garden", "taxes"]
    reg["current"] = {"name": "garden", "set_by": "mind"}
    cfg = _cfg(tmp_path, {"taxes": [r"\binvoice\b", r"\bvat\b", r"\breceipt\b"]})
    msgs = _talk("taxes: the invoice", "vat on the receipt, taxes", "another invoice and receipt for taxes", "vat vat taxes")
    assert nav.auto_shift_compass(msgs, config_dir=cfg) == "taxes"
    assert reg["set"] == [("taxes", "mind")]


def test_unknown_topics_never_become_headings(reg, tmp_path):
    reg["corridors"] = ["garden"]
    msgs = _talk("client website on cloudfront", "the client figma landing page", "client website", "website client")
    assert nav.auto_shift_compass(msgs, config_dir=_cfg(tmp_path)) is None
    assert reg["set"] == []
    assert not any(e.get("type") == "heading_new_request" for e in reg["pushed"])


def test_no_headings_no_shift(reg, tmp_path):
    assert nav.auto_shift_compass(_talk("anything at all"), config_dir=_cfg(tmp_path)) is None


def test_user_set_heading_is_deferred_to(reg, tmp_path):
    reg["corridors"] = ["garden", "taxes"]
    reg["current"] = {"name": "garden", "set_by": "user"}
    msgs = _talk("taxes taxes", "taxes", "taxes taxes", "taxes")
    assert nav.auto_shift_compass(msgs, config_dir=_cfg(tmp_path)) is None


def test_name_with_separators_matches(reg, tmp_path):
    s = nav.score_conversation(_talk("the garden plan", "garden_plan again"), ["garden-plan", "taxes"], config_dir=_cfg(tmp_path))
    assert s["garden-plan"] > 0 and s["taxes"] == 0


def test_invalid_keyword_regex_is_skipped(reg, tmp_path):
    cfg = _cfg(tmp_path, {"taxes": ["[unclosed", r"\bvat\b"]})
    s = nav.score_conversation(_talk("vat"), ["taxes"], config_dir=cfg)
    assert s["taxes"] >= 1


def test_never_raises(reg):
    assert nav.auto_shift_compass([{"role": "user", "content": None}], config_dir="/nonexistent") is None


def test_agent_passes_config_dir():
    src = (ROOT / "harness" / "agent.py").read_text(encoding="utf-8")
    assert "config_dir=" in src.split("auto_shift_compass", 1)[1][:600]
