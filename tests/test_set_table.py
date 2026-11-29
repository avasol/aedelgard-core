"""THE SET TABLE (v0.19.3) — the mind writes GFM tables; the chat sets them.

Field observation (2026-07-12): a
well-formed markdown table rendered as inline pipe-soup — `| Factor | What
drives it | Example range | |---|---|---| ...` — because md() had no table
block and the paragraph fallback joined the rows with spaces. Same turn
showed `*lethal*` raw: no single-asterisk emphasis either.

These tests run the REAL renderer (extracted verbatim from the template)
in node, so the guard tests behaviour, not strings.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = (ROOT / "tower" / "templates" / "chat.html").read_text(encoding="utf-8")

node = shutil.which("node")


def _render(markdown_src: str) -> str:
    m = re.search(r"(function esc\(s\).*?return out\.join\(''\);\s*\n\s*\})",
                  TEMPLATE, re.S)
    assert m, "could not extract md() from chat.html"
    import json
    js = (m.group(1)
          + f"\nprocess.stdout.write(md({json.dumps(markdown_src)}));")
    r = subprocess.run([node, "-e", js], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:400]
    return r.stdout


SAMPLE_TABLE = """Where the pieces are:

| Factor | What drives it | Example range |
|---|---|---|
| base_distance | real km on the map (M4) | the ground truth |
| terrain_multiplier | wasteland terrain | x0.8 road -> x3.0 badlands |

The design questions follow."""


@pytest.mark.skipif(node is None, reason="node not available")
def test_gfm_table_renders_as_table():
    html = _render(SAMPLE_TABLE)
    assert "<table>" in html and "</table>" in html
    assert "<th>Factor</th>" in html
    assert "<td>base_distance</td>" in html
    assert html.count("<tr>") == 3          # header + 2 rows
    assert "|---|" not in html              # no pipe-soup survives


@pytest.mark.skipif(node is None, reason="node not available")
def test_table_does_not_swallow_neighbours():
    html = _render(SAMPLE_TABLE)
    assert "<p>Where the pieces are:</p>" in html
    assert "<p>The design questions follow.</p>" in html


@pytest.mark.skipif(node is None, reason="node not available")
def test_single_asterisk_emphasis():
    html = _render("this makes M3's drama *lethal*, truly")
    assert "<em>lethal</em>" in html


@pytest.mark.skipif(node is None, reason="node not available")
def test_bold_still_bold_and_tables_escape_html():
    html = _render("**firm** and | a | b |\n|---|---|\n| <script> | ok |")
    assert "<strong>firm</strong>" in html
    assert "&lt;script&gt;" in html          # esc() runs inside cells


@pytest.mark.skipif(node is None, reason="node not available")
def test_plain_pipes_in_prose_stay_prose():
    html = _render("use a | b syntax here\nand more text")
    assert "<table>" not in html


def test_web_app_twin_carries_the_same_fix():
    twin = Path("/nonexistent/sibling/public/app.html")
    if not twin.exists():
        pytest.skip("aedelgard site repo not present")
    s = twin.read_text(encoding="utf-8")
    assert "<em>$1</em>" in s
    assert "'<th>'+c" in s.replace(" ", "") or "<th>" in s
    assert ".msg .body table{border-collapse:collapse" in s
