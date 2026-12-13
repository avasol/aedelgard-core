"""Provenance for drawers that went through a full `mempalace mine`.

The fast path binds origin/confidence/session at write time
(palace._bind_drawer_meta). A drawer that went through `mine` instead (fast
path failed, or a queued re-mine) gets them here, from the header that
palace.add_drawer writes into the drawer file. This replaces the patched
miner.py that used to read that header inside mempalace.
"""
from pathlib import Path


def parse_header(text: str) -> dict:
    """Read `- origin:` / `- confidence:` / `- session:` / `- mind_version:`
    from a drawer file's first 30 lines (the header add_drawer writes).
    Malformed values are skipped, never raised."""
    out: dict = {}
    for line in text.splitlines()[:30]:
        line = line.strip().lstrip("-").strip()
        key, sep, val = line.partition(":")
        key, val = key.strip().lower(), val.strip()
        if not sep or not val:
            continue
        if key == "origin":
            out["origin"] = val.lower()
        elif key == "confidence":
            try:
                out["confidence"] = max(0.0, min(1.0, float(val)))
            except ValueError:
                pass
        elif key in ("session", "session_id"):
            out["session_id"] = val
        elif key == "mind_version":
            out["mind_version"] = val
    return out


def stamp_batch(batch_dir: Path, paths: list[str] | None, drawers_collection) -> int:
    """Stamp provenance from each mined file's header onto its drawers.

    The fast path binds these at write time (_bind_drawer_meta); a drawer that
    went through a full `mine` (fast path failed, or a queued re-mine) gets
    them here. Same aim as the corridor stamp: exact `source_file` match, and
    a key the drawer already carries is never overwritten (an `origin` of
    `unknown` counts as unset). Returns the number of drawers written."""
    if paths is None:
        paths = [str(f) for f in Path(batch_dir).rglob("*.md")]
    col = None
    written = 0
    for p in paths:
        try:
            wanted = parse_header(Path(p).read_text(encoding="utf-8"))
        except OSError:
            continue
        if not wanted:
            continue
        if col is None:
            col = drawers_collection()
            if col is None:
                return 0
        got = col.get(where={"source_file": str(p)}, include=["metadatas"])
        ids, metas = [], []
        for i, m in zip(got.get("ids") or [], got.get("metadatas") or []):
            meta = dict(m or {})
            missing = {k: v for k, v in wanted.items()
                       if k not in meta or (k == "origin" and meta[k] == "unknown")}
            if missing:
                meta.update(missing)
                ids.append(i)
                metas.append(meta)
        if ids:
            col.update(ids=ids, metadatas=metas)
            written += len(ids)
    return written

