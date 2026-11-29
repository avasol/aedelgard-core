"""THE COLD-START FINGERPRINT (docs/SPEC_prefix_fingerprint.md — lever 6).

The ledger could say ``cache_write`` was 0 or 4,855, but not *why*: a steady
append and a cold start looked alike until you counted writes and reasoned
backwards. This module turns the guess into a record — a short hash of the
**cacheable prefix alone**.

The system prompt is two blocks: ``[0]`` the stable, cache-marked block and
``[1]`` the dynamic tail (daily logs + the clock). Hashing the *whole* system
text would produce a value that moves every turn — tagging every row "cold",
worse than no tag. So the fingerprint covers ONLY the block(s) carrying
``cache_control``. Two runs of the same body with nothing changed must produce
the same fingerprint; a restart that rewrote the prefix must produce a
different one.

Pure stdlib (json/hashlib) — no harness imports — and it NEVER raises: junk
input degrades to ``None`` or an empty contribution, never to a broken turn.
"""

import hashlib

# ␞ block separator — the same one harness/prompt_trace.py uses between blocks.
_SEP = "\u241e"


def fingerprint(system_blocks) -> str | None:
    """Return the 12-hex-char sha256 of the cacheable prefix, or ``None``.

    Collects the text of every block whose ``cache_control`` is truthy, in
    order, coercing ``b.get("text")`` to str (``None`` contributes ""). When no
    block is cache-marked there is no prefix to fingerprint, so this returns
    ``None``. Non-dict blocks are skipped. Never raises.
    """
    try:
        parts = []
        for block in system_blocks or []:
            if not isinstance(block, dict):
                continue  # a bare string/list has no cache_control
            if not block.get("cache_control"):
                continue
            text = block.get("text")
            parts.append("" if text is None else str(text))
        if not parts:
            return None
        joined = _SEP.join(parts)
        return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:12]
    except Exception:
        return None
