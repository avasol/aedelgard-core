"""LOW-LEVEL PATH GUARD — a memory_dir that is an object repr is not a path.

Sealed 2026-09-20. Wound: unit tests set `agent.memory = MagicMock()` without
giving it a `memory_dir`. Every writer that did `str(self.memory.memory_dir)`
(agent.py: trace_call, shadow_observe, archive_cascade) faithfully stringified
the mock's repr — `<MagicMock name='mock.memory_dir' id='...'>` — and then
`mkdir`'d that string into the repository root. The result was three junk
directories per test run, one of which (aedelgard-body) wrote real
prompt_trace blobs and fresh_narrative_shadow records inside it.

The writers are non-fatal by design (a trace failure never touches a live
turn), so the failure was silent — three strikes of the same class:
bridge-splat, journal-replay-shape, tool-result-image. All of them: innocent
at the source, lossy at the destination. The lesson generalised into scar
S001 (Cross-Boundary Shape Verification); this module is its first descent
into CODE — a guard, not a sermon.

Dependency-free on purpose: prompt_trace and fresh_narrative must be
importable from anywhere without dragging in the heavy memory stack.
"""

from __future__ import annotations


def is_mockish_dir(p) -> bool:
    """True if `p` stringifies to an object repr rather than a real directory.

    A legitimate memory_dir is a str or a pathlib.Path describing a real
    location. A MagicMock (or any object) stringifies to `<...>` — never a
    path a caller intended to write to.
    """
    s = str(p)
    if not s:
        return True
    if s.startswith("<") and s.endswith(">"):
        return True
    for marker in ("MagicMock", "Mock name=", "object at 0x", "AsyncMock"):
        if marker in s:
            return True
    return False
