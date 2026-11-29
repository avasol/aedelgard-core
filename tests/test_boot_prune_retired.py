"""boot_prune is RETIRED (I-024 sibling) — the boot no longer bulk-deletes drawer rows.

Why this exists
---------------
`boot_prune()` (harness/palace.py, v0.25.7) ran on EVERY boot and, whenever the
drawer count exceeded `_PRUNE_THRESHOLD` (50 000), issued unattended
`coll._collection.delete(where={"room": ...})` / `{"origin": ...}` calls.

Three independent reasons to retire it, each measured at source 2026-11-05:

1. DEAD BY CONSTRUCTION. Its only targets were `_EPHEMERAL_ROOMS`
   ("trim", "transcript", "telemetry") and `_EPHEMERAL_ORIGINS`
   ("transcript", "telemetry", "raw"). On the live palace (131 140 drawers)
   every one of those six filters matches ZERO rows, so the documented run
   reads "131140 -> 131140 (0 removed)". Its premise — "deleting noise brings
   the count under 50k" — is broken: the palace is 2.6x over the threshold in
   GENUINE rows, so no amount of filter-matching could ever lower it.

2. A GUARD THAT CANNOT BITE IS A LOG LINE PRETENDING TO BE A GUARD. The
   threshold's stated purpose (stay under SQLite's "too many SQL variables"
   ceiling) was never achieved by it — the instruments were fixed by paging
   instead (I-022, `iter_drawer_meta`). The ceiling no longer needs this.

3. LATENT POLICY VIOLATION. It is a blanket, unaudited, unattended
   `delete(where=...)` at every boot — exactly the shape RETENTION_POLICY.md
   §3 guard 2 forbids ("demotion is per-drawer, aimed, dry-run first — never a
   blanket delete(where=...)"). It had no manifest, no dry-run, and no tests.

The useful migration that shipped BESIDE it — the one-time, receipt-gated,
backed-up base64 noise purge (`boot_noise_purge`) — is NOT part of this
retirement and must keep running. These tests guard both facts.
"""

from pathlib import Path

import harness.boot as boot_mod
import harness.palace as palace_mod

_REPO = Path(__file__).resolve().parent.parent


def _src(rel: str) -> str:
    return (_REPO / rel).read_text(encoding="utf-8")


def test_boot_prune_symbol_is_gone():
    """The function itself is retired — present today, absent after the cut."""
    assert not hasattr(palace_mod, "boot_prune"), (
        "boot_prune still exists in harness.palace; it was retired (I-024 sibling)"
    )


def test_prune_constants_are_gone():
    """The dead-on-arrival filters and their unreachable threshold are removed."""
    for name in ("_PRUNE_THRESHOLD", "_EPHEMERAL_ROOMS", "_EPHEMERAL_ORIGINS"):
        assert not hasattr(palace_mod, name), f"harness.palace.{name} still exists"


def test_boot_does_not_call_boot_prune():
    """The boot sequence no longer invokes it. (A comment naming the retirement
    is fine; an import or a call is not.)"""
    import re

    src = _src("harness/boot.py")
    assert not re.search(r"import\s+boot_prune|boot_prune\s*\(", src), (
        "harness/boot.py still imports or calls boot_prune"
    )


def test_no_module_calls_boot_prune():
    """No executable callsite survives anywhere in the shipped harness."""
    import re

    hits = []
    for p in (_REPO / "harness").rglob("*.py"):
        src = p.read_text(encoding="utf-8")
        if re.search(r"import\s+boot_prune|boot_prune\s*\(", src):
            hits.append(str(p))
    assert not hits, f"boot_prune still imported/called in: {hits}"


def test_ephemeral_delete_shape_is_gone():
    """The blanket delete(where={"room"/"origin": ...}) shape is gone from palace.py."""
    src = _src("harness/palace.py")
    assert 'where={"room"' not in src, (
        "the unattended delete(where={'room': ...}) shape survives in palace.py"
    )
    assert 'where={"origin"' not in src, (
        "the unattended delete(where={'origin': ...}) shape survives in palace.py"
    )


def test_boot_still_runs_the_noise_purge():
    """Retiring the prune must NOT take the backed-up, receipt-gated migration with it."""
    assert hasattr(palace_mod, "boot_noise_purge"), (
        "boot_noise_purge was collateral damage; it is a separate, guarded migration"
    )
    assert "boot_noise_purge" in _src("harness/boot.py"), (
        "harness/boot.py no longer invokes the one-time noise purge"
    )
