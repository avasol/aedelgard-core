"""THE PILLS, Tower — docs/SPEC_pills.md P4 (parsePills mirrors harness/pills.py)."""
import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")
CASES = json.loads((ROOT / "tests" / "fixtures" / "pills_cases.json").read_text(encoding="utf-8"))


def _fn(name):
    assert name == "parsePills"
    m = re.search(r"/\* pills:begin \*/(.*?)/\* pills:end \*/", HTML, re.S)
    assert m, "pills:begin/end markers not found"
    assert "function parsePills(" in m.group(1)
    return m.group(1)


def _node(src):
    out = subprocess.run(["node", "-e", src], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return out.stdout


def test_parse_pills_matches_fixture():
    fn = _fn("parsePills")
    script = (fn + "\nconst cases = " + json.dumps(CASES) + ";\n"
              "console.log(JSON.stringify(cases.map(c => parsePills(c.text))));\n")
    got = json.loads(_node(script))
    for case, res in zip(CASES, got):
        assert res["text"] == case["clean"], case["name"]
        assert res["options"] == case["options"], case["name"]


def test_parse_pills_tolerates_non_string():
    fn = _fn("parsePills")
    got = json.loads(_node(fn + "\nconsole.log(JSON.stringify(parsePills(null)));"))
    assert got["options"] == []


def test_pills_markup_contract():
    assert 'class="pills"' in HTML or "className='pills'" in HTML or 'className="pills"' in HTML
    assert "'pill'" in HTML or '"pill"' in HTML or 'class="pill"' in HTML
    assert "Send: " in HTML


def test_labels_use_textcontent():
    i = HTML.find("function renderPills")
    assert i >= 0, "renderPills not found"
    body = HTML[i:i + 2500]
    assert "textContent" in body
    assert "innerHTML" not in body.split("\n  function ", 1)[0]


def test_parse_pills_used_on_render_paths():
    assert HTML.count("parsePills(") >= 3  # definition + live + history


def test_sending_clears_pills():
    assert re.search(r"querySelectorAll\(['\"]\.pills['\"]\)", HTML)
