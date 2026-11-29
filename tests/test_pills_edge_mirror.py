"""THE PILLS, EDGE MIRROR — the third copy of the grammar (2026-10-27).

The `parsePills` function lives in THREE places that must never drift:
harness/pills.py (reference), tower/templates/chat.html, and the Edge widget
tower/edge_widget/index.html. Only the first two were node-tested; the Edge
copy could drift silently. This test pins it to the same shared fixture, so
the escaped-delimiter fix (docs/SPEC_pills_escaped_delims.md) lands in all
three at once.
"""
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EDGE = (ROOT / "tower" / "edge_widget" / "index.html").read_text(encoding="utf-8")
CASES = json.loads((ROOT / "tests" / "fixtures" / "pills_cases.json").read_text(encoding="utf-8"))


def _fn():
    m = re.search(r"/\* pills:begin \*/(.*?)/\* pills:end \*/", EDGE, re.S)
    assert m, "edge pills:begin/end markers not found"
    assert "function parsePills(" in m.group(1)
    return m.group(1)


def _node(src):
    out = subprocess.run(["node", "-e", src], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return out.stdout


def test_edge_parse_pills_matches_fixture():
    fn = _fn()
    script = (fn + "\nconst cases = " + json.dumps(CASES) + ";\n"
              "console.log(JSON.stringify(cases.map(c => parsePills(c.text))));\n")
    got = json.loads(_node(script))
    for case, res in zip(CASES, got):
        assert res["text"] == case["clean"], case["name"]
        assert res["options"] == case["options"], case["name"]


def test_edge_parse_pills_tolerates_non_string():
    got = json.loads(_node(_fn() + "\nconsole.log(JSON.stringify(parsePills(null)));"))
    assert got["options"] == []
