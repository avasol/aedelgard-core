"""THE ANSWER GRID — grammar parity (Python vs the page), sealing, follow-up."""
import json
import subprocess
from pathlib import Path

import pytest

from harness import ask_grid, constitution, notarize

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads((ROOT / "tests" / "fixtures" / "ask_grid_cases.json").read_text(encoding="utf-8"))
JS = ROOT / "tower" / "static" / "signal-ask-grid.js"


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_python_matches_fixture(case):
    clean, grid = ask_grid.split(case["text"])
    assert clean == case["clean"]
    assert grid == case["grid"]


def test_page_parser_matches_fixture():
    script = ("const g = require(" + json.dumps(str(JS)) + ");\n"
              "const cases = " + json.dumps(CASES) + ";\n"
              "console.log(JSON.stringify(cases.map(c => g.parseAskGrid(c.text))));\n")
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    for case, res in zip(CASES, json.loads(out.stdout)):
        assert res["text"] == case["clean"], case["name"]
        assert res["grid"] == case["grid"], case["name"]


def test_plain_surfaces_get_a_numbered_list():
    text = "Before.\n\n[[ask: Plan]]\n- A\n- B\n[[/ask]]"
    plain = ask_grid.as_plain(text)
    assert "[[ask" not in plain and "1. A" in plain and "2. B" in plain
    assert ask_grid.as_plain("no grid") == "no grid"


def _rows(*pairs):
    return [{"text": t, "answer": a} for t, a in pairs]


def test_answers_are_sealed_without_a_model(tmp_path):
    rows = _rows(("Ship Friday", "yes"), ("Short changelog", "no"), ("Rename the door", "later"))
    out = ask_grid.answer(tmp_path, "abcdef0123", "Release", "release", rows, "Keep it calm.")
    assert not out["held"]
    assert len(out["sealed"]) == 2
    docs = notarize.load_documents(tmp_path)
    kinds = sorted((d["meta"]["kind"], d["meta"]["status"], d["verified"]) for d in docs.values())
    assert kinds == [("decision", "active", True), ("note", "proposed", True)]
    assert "(grid abcdef0123)" in out["message"]
    assert "Keep it calm." in out["message"]
    assert ask_grid.load_state(tmp_path)["grids"]["abcdef0123"]["follow_up"] == "pending"


def test_an_explain_holds_everything(tmp_path):
    rows = _rows(("Ship Friday", "yes"), ("Short changelog", "explain"))
    out = ask_grid.answer(tmp_path, "abcdef0123", "", "", rows)
    assert out["held"] and out["sealed"] == []
    assert notarize.load_documents(tmp_path) == {}
    assert "Do not act on the other rows" in out["message"]
    assert ask_grid.after_turn(tmp_path, out["message"], "Here is why.") == ""


def test_follow_up_is_sealed_once(tmp_path):
    out = ask_grid.answer(tmp_path, "abcdef0123", "Release", "release", _rows(("Ship Friday", "yes")))
    reply = "Done: tagged.\n\n[[options: Next | Stop]]"
    doc_id = ask_grid.after_turn(tmp_path, out["message"], reply)
    assert doc_id.startswith("release/")
    doc = notarize.load_documents(tmp_path)[doc_id]
    assert "Done: tagged." in doc["body"] and "[[options" not in doc["body"]
    assert ask_grid.after_turn(tmp_path, out["message"], reply) == ""
    assert ask_grid.after_turn(tmp_path, "an ordinary message", reply) == ""


def test_nothing_answered_is_refused(tmp_path):
    with pytest.raises(ValueError):
        ask_grid.answer(tmp_path, "abcdef0123", "", "", _rows(("A", "maybe")))


def test_constitution_teaches_the_grid():
    ids = [a["id"] for a in constitution.ARTICLES]
    assert ids.index("grid") == ids.index("pills") + 1
    assert "[[ask:" in constitution.GRID and "Explain" in constitution.GRID
    assert len(constitution.GRID.split()) <= 90
