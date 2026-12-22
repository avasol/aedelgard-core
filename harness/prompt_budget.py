"""THE PROMPT BUDGET — the body holds each layer to a size, not the mind's intentions.

Three uses of one measurement (the UTF-8 bytes of a layer as it rides):

    told, not cut   A layer over its budget rides whole. The body adds one
                    line at the tail of the stable block naming the layer and
                    by how much it is over, and Prompt Studio marks it. The
                    mind trims it, or asks its person to raise the budget.
                    (config/CORE.md keeps its own hard cut: harness/memory.py.)
    disk truth      After a write_file, edit_file or run_shell that changed a
                    config/*.md file, the tool result carries the file's real
                    size and hash, read from disk by the body, so a report of
                    "what I wrote" comes from the disk and not from the mind.
    release ceiling SHIPPED_CEILINGS bounds what a fresh install carries;
                    tests/test_prompt_budget.py fails when a release grows
                    past them, so a cut prompt cannot creep back.

Budgets for a mind live in config/prompt_budget.json, {"layers": {id: bytes}},
merged over DEFAULT_BUDGETS. A layer id set to 0 or null has no budget.

The daily logs are the one layer that is CUT, not told: it is uncached and
grows all day. Its caps, in characters, live in the same file under
{"caps": {"daily_today": chars, "daily_yesterday": chars}}, merged over
DEFAULT_CAPS (harness/daily_digest.py applies them). 0 or null lifts a cap.
"""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

log = logging.getLogger("aedelgard.prompt_budget")

BUDGET_FILE = "prompt_budget.json"
NOTE_LAYER = "budget"

# A mind's layers, in bytes as they ride. Generous on purpose: the largest
# persona template is ~3.5 KB; a person tightens their own mind in the file.
DEFAULT_BUDGETS = {"soul": 8192, "memory": 16384, "project_context": 16384}

# The daily-log caps, in characters (harness/daily_digest.py). Unchanged from
# the hard-coded caps of body PR #99: the newest part of today rides, the
# older entries are compacted, then dropped with a pointer to the file.
DEFAULT_CAPS = {"daily_today": 8000, "daily_yesterday": 8000}

# What a fresh install may carry, in bytes. Measured 2026-12-20 (1.30.4-mind)
# plus about 5%. Raising one is a decision: do it in the PR that needs it and
# say why there.
SHIPPED_CEILINGS = {
    "constitution": 9700,      # every article, the Workshop included (8,834 after
                               # the two principles joined the Authority, 2026-12-20;
                               # 9,531 with the Grid, the maintainer's choice 2026-12-22)
    "soul": 3700,              # the largest persona template (3,455)
    "memory": 300,             # the shipped config/MEMORY.md layer (231)
    "skills_index": 2300,      # the seeded default skills (2,119)
    "tools": 12000,            # every core tool definition, as JSON (11,382)
}


def load(config_dir) -> dict:
    """DEFAULT_BUDGETS with config/prompt_budget.json over it; a missing or
    broken file leaves the defaults. Only positive whole numbers count."""
    budgets = dict(DEFAULT_BUDGETS)
    try:
        raw = json.loads((Path(config_dir) / BUDGET_FILE).read_text(encoding="utf-8"))
        layers = raw.get("layers") if isinstance(raw, dict) else None
    except (OSError, ValueError):
        layers = None
    for lid, value in (layers or {}).items():
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            budgets[lid] = value
        else:
            budgets.pop(lid, None)
    return budgets


def load_caps(config_dir) -> dict:
    """DEFAULT_CAPS with the file's "caps" over it. A cap set to 0 or null is
    lifted (absent from the result); a missing or broken file leaves the
    defaults."""
    caps = dict(DEFAULT_CAPS)
    try:
        raw = json.loads((Path(config_dir) / BUDGET_FILE).read_text(encoding="utf-8"))
        given = raw.get("caps") if isinstance(raw, dict) else None
    except (OSError, ValueError):
        given = None
    for cid, value in (given or {}).items():
        if cid not in DEFAULT_CAPS:
            continue
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            caps[cid] = value
        else:
            caps.pop(cid, None)
    return caps


def layer_bytes(parts, sep: str) -> dict:
    """{layer id: bytes} for (layer id, text) pieces, joined the way they ride."""
    texts: dict[str, list[str]] = {}
    for lid, text in parts:
        texts.setdefault(lid, []).append(text)
    return {lid: len(sep.join(t).encode("utf-8")) for lid, t in texts.items()}


def over(sizes: dict, budgets: dict) -> list[tuple[str, int, int]]:
    """(layer id, bytes, budget) for every measured layer over its budget."""
    return [(lid, n, budgets[lid]) for lid, n in sizes.items()
            if budgets.get(lid) and n > budgets[lid]]


def note(overs, sources: dict) -> str:
    """The line the mind reads when a layer is over; '' when none is."""
    if not overs:
        return ""
    items = "; ".join(f"{sources.get(lid, lid)} is {n:,} bytes, {n - b:,} over its {b:,}-byte budget"
                      for lid, n, b in overs)
    return (f"# Prompt budget\n\n[The body measured your prompt: {items}. It still rides whole. "
            f"Trim it, or ask your person to raise the budget in config/{BUDGET_FILE}.]")


_warned: dict[str, int] = {}


def warn_once(overs) -> None:
    """One body.log warning per layer per size, not one per turn."""
    for lid, n, b in overs:
        if _warned.get(lid) != n:
            _warned[lid] = n
            log.warning("prompt layer %s is %d bytes, over its %d-byte budget by %d",
                        lid, n, b, n - b)


# ── disk truth ────────────────────────────────────────────────────────

def snapshot(config_dir) -> dict:
    """{file name: (size, mtime_ns)} for config/*.md; {} when unreadable."""
    out = {}
    try:
        for p in Path(config_dir).glob("*.md"):
            st = p.stat()
            out[p.name] = (st.st_size, st.st_mtime_ns)
    except OSError:
        pass
    return out


def disk_report(config_dir, before: dict) -> str:
    """One line per config/*.md file that changed since ``before``: its size
    and sha256 as the disk has them now. '' when nothing changed."""
    after = snapshot(config_dir)
    lines = []
    for name in sorted(set(before) | set(after)):
        if before.get(name) == after.get(name):
            continue
        if name not in after:
            lines.append(f"config/{name}: removed (was {before[name][0]:,} bytes).")
            continue
        try:
            sha = hashlib.sha256((Path(config_dir) / name).read_bytes()).hexdigest()[:12]
        except OSError:
            continue
        was = f"was {before[name][0]:,}" if name in before else "new file"
        lines.append(f"config/{name}: {after[name][0]:,} bytes on disk ({was}), sha256 {sha}.")
    if not lines:
        return ""
    return ("[body, read from disk after this call] " + " ".join(lines)
            + " Quote these figures when you report the change.")
