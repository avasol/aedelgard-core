"""The slash picker must not glue a command to its arguments.

Field bug (Win11, 1.27.63): typing "/drone setup" and pressing Enter while the
picker was open sent "/dronesetup" - the picker rebuilt the input as
cmd + rest.trimStart() with a space only for /supreme. The completion is now one
pure function, slashComplete(cmd, value), used by both the Enter/Tab path and
the mouse path.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

CHAT = Path(__file__).resolve().parent.parent / "tower" / "templates" / "chat.html"


def _extract(src, name):
    i = src.index("function " + name + "(")
    j = src.index("{", i)
    depth = 0
    for k in range(j, len(src)):
        if src[k] == "{":
            depth += 1
        elif src[k] == "}":
            depth -= 1
            if depth == 0:
                return src[i:k + 1]
    raise AssertionError("unbalanced " + name)


CASES = [
    ("/drone", "/drone setup", "/drone setup"),
    ("/drone", "/drone   setup", "/drone setup"),
    ("/drone", "/dro setup", "/drone setup"),
    ("/drone", "/drone use anthropic claude-haiku-5-5", "/drone use anthropic claude-haiku-5-5"),
    ("/drone", "/dr", "/drone"),
    ("/drone", "/", "/drone"),
    ("/status", "/sta", "/status"),
    ("/supreme", "/sup", "/supreme "),
    ("/supreme", "/supreme do the thing", "/supreme do the thing"),
]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_slash_complete_keeps_the_space():
    src = CHAT.read_text(encoding="utf-8")
    fn = _extract(src, "slashComplete")
    script = fn + "\nconst cases=" + json.dumps(CASES) + ";\n" \
        "process.stdout.write(JSON.stringify(cases.map(c=>slashComplete(c[0],c[1]))));"
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=20)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    for (cmd, value, want), g in zip(CASES, got):
        assert g == want, (cmd, value, g, want)


def test_both_picker_paths_use_the_one_function():
    src = CHAT.read_text(encoding="utf-8")
    assert "trimStart()" not in src.replace(_extract(src, "slashComplete"), ""), \
        "the old glueing expression must be gone outside slashComplete"
    # Both picker paths (mouse + Enter/Tab) reach slashComplete: directly, or
    # through the one shared chooser (_chooseCommand, convoy 8 U5).
    if "function _chooseCommand(" in src:
        chooser = _extract(src, "_chooseCommand")
        assert "slashComplete(" in chooser
        assert src.count("_chooseCommand(") >= 3  # definition + Enter/Tab + mouse
    else:
        assert src.count("slashComplete(") >= 3  # definition + Enter/Tab + mouse
