"""M2 (docs/SPEC_convoy4.md): /manifest in the common tongue."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from harness import commands as cm  # noqa: E402
from harness import manifest  # noqa: E402

LEDGER = """# MANIFEST
prose line
## In flight
- id=A1 status=RUNNING what="first thing"
- id=A2 what="second thing"
## Empty section
## Done
- id=D1 status=DONE what="old"
- id=D2 status=DONE what="older"
"""


def test_summary_lists_open_sections_and_counts_done():
    t = manifest.summary_text(manifest.parse(LEDGER))
    assert "**In flight**" in t
    assert "- A1 · RUNNING · first thing" in t
    assert "- A2 · — · second thing" in t
    assert "Empty section" not in t
    assert "Done: 2" in t
    assert "D1" not in t


def test_summary_cuts_long_what_and_respects_limit():
    long = "## Later\n" + "".join(
        f'- id=L{i} what="{"w" * 200}"\n' for i in range(60))
    t = manifest.summary_text(manifest.parse(long), limit=500)
    assert len(t) <= 500
    assert t.rstrip().endswith("… more in the Tower: /manifest")
    first = [ln for ln in t.splitlines() if ln.startswith("- L0")][0]
    assert first.endswith("…") and len(first.split(" · ", 2)[2]) <= 81


def test_summary_empty_and_never_raises():
    assert manifest.summary_text([]) == "The build ledger is empty."
    assert manifest.summary_text(None) == "The build ledger is empty."
    assert manifest.summary_text([{"title": "x", "items": []}]) == "The build ledger is empty."


def test_manifest_is_registered_last_and_existing_order_kept():
    names = [c.name for c in cm.registry()]
    assert names[-1] == "manifest"
    assert names[:9] == ["new", "status", "compact", "soul", "model", "supreme",
                         "drone", "runtime", "coms"]
    c = [c for c in cm.registry() if c.name == "manifest"][0]
    assert c.arg == "none"
    assert c.description == "Show the build ledger."
    cm.validate(cm.registry())


def _handler():
    return [c for c in cm.registry() if c.name == "manifest"][0].handler


def test_handler_reads_ctx_memory_dir(tmp_path):
    (tmp_path / "MANIFEST.md").write_text(LEDGER, encoding="utf-8")

    class Ctx:
        def memory_dir(self):
            return str(tmp_path)

    out = _handler()(Ctx(), "")
    assert out["kind"] == "text"
    assert "- A1 · RUNNING · first thing" in out["text"]


def test_handler_without_memory_dir_says_so():
    class Bare:
        pass

    class Broken:
        def memory_dir(self):
            raise RuntimeError("no")

    for ctx in (Bare(), Broken()):
        assert _handler()(ctx, "") == {"kind": "text", "text": "This door has no build ledger."}


def test_tower_command_ctx_exposes_memory_dir():
    src = (ROOT / "tower/app.py").read_text(encoding="utf-8")
    start = src.index("class _CommandCtx")
    assert "def memory_dir(self)" in src[start:start + 20000]
