"""The palace as a map — read-only shapes for the Tower's 3D viewer (/palace).

What a memory technically IS, and what each view here is drawn from:

  drawer      a verbatim text chunk in the `mempalace_drawers` Chroma
              collection: one row in chroma.sqlite3 (text + metadata: wing,
              room, hall, lifecycle_status, filed_at, superseded_by, ...) and
              one embedding vector in the HNSW index.
  wing/room   where a drawer was filed (metadata) -> the architecture.
  hall        the topic the miner classified it into (metadata) -> colour.
  position    inside a room, the 3 principal components of the drawers' REAL
              embedding vectors: near in the room == near in meaning.
  neighbour   the true nearest vectors in the index, wherever they are filed.
  corridor    the heading (metadata) a drawer was filed under -> the corridors.
  date        content_date metadata, else filed_at -> the order inside a
              corridor, and the palace month by month.
  knowledge   temporal triples in knowledge_graph.sqlite3 (subject, predicate,
              object, valid_from, valid_to).

Everything here only READS. Structure comes straight from SQLite opened
`mode=ro` (a paged Chroma metadata read is MEASURED at 32-45s on a grown
palace; one GROUP BY is not). Vectors come through the collection the harness
already holds. When vectors are unavailable the room still renders, laid out
by hall, and says so (`layout`).
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import math
import re
import sqlite3
from pathlib import Path

from . import palace_io

log = logging.getLogger("aedelgard.palace_map")

COLLECTION = "mempalace_drawers"
ROOM_LIMIT = 1500          # drawers drawn per room (evenly sampled beyond it)
CORRIDOR_LIMIT = 600       # drawers drawn per corridor (evenly sampled beyond it)
NEIGHBOURS = 8
TEXT_CAP = 6000
KG_CAP = 4000
_CHUNK = 400               # ids per SQL IN (...) / per vector read

# mempalace >= 3.12 files bookkeeping rows beside the drawers: the convo miner's
# registry row (ingest_mode=registry, id _reg_...) and the format miner's empty-
# file sentinel (is_sentinel, id sentinel_...). They are not memories, so the
# map never counts or draws them. Nothing writes is_sentinel=false.
NOT_BOOKKEEPING = """NOT EXISTS (SELECT 1 FROM embedding_metadata b WHERE b.id = x.id AND (
        (b.key = 'ingest_mode' AND b.string_value = 'registry')
        OR (b.key = 'is_sentinel' AND COALESCE(b.string_value, '') NOT IN ('false', 'False', '0')
            AND COALESCE(b.int_value, 1) != 0)))
    AND x.embedding_id NOT LIKE '\\_reg\\_%' ESCAPE '\\'
    AND x.embedding_id NOT LIKE 'sentinel\\_%' ESCAPE '\\'"""
_FROM = """FROM (SELECT * FROM embeddings x WHERE """ + NOT_BOOKKEEPING + """) e
    JOIN segments s ON s.id = e.segment_id
    JOIN collections c ON c.id = s.collection"""
# mempalace >= 3.12 stores a string it had to escape (a NUL, a lone surrogate)
# behind this prefix (mempalace/stored_text.py); the map shows it unescaped.
_ESC_PREFIX = "\x01mpesc:"
_ESC_SEQ = re.compile(r"\\(\\|0|u[0-9A-F]{4})")


def unescape(text):
    """A stored string as it was written; anything without the prefix as is."""
    if not isinstance(text, str) or not text.startswith(_ESC_PREFIX):
        return text
    def _one(m):
        seq = m.group(1)
        return "\\" if seq == "\\" else "\x00" if seq == "0" else chr(int(seq[1:], 16))
    return _ESC_SEQ.sub(_one, text[len(_ESC_PREFIX):])


_META_KEYS = ("wing", "room", "hall", "lifecycle_status", "filed_at", "content_date",
              "source_file", "corridor", "superseded_by", "origin", "confidence",
              "entities", "chunk_index")


# ── the miner's date regexes, repaired in the running process ───────────────
#
# A frozen (or pip-installed) `mempalace.miner` can still carry the opening
# pair of date patterns, and those two bugs land IN THE PALACE, not just on
# screen:
#
#   * `\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b` never matches an agent-filed
#     drawer's own stamp, "2026-11-09T17-30-24": the 'T' after the day is a
#     word character, so the trailing \b fails and the drawer loses its date.
#   * `\b(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\b` reads a hyphenated version slug
#     ("release-1-28-74") as a slash date and files the drawer as 1974 -- one
#     such drawer drags a corridor's span and the palace's month axis decades
#     out of place (palace_map's MIN_YEAR / MAX_YEAR guard is the second line
#     of defence; this is the first).
#
# Both are digit-bounded / slash-only now. The mined drawers are whoever wrote
# them at mining time, but Route A Mind scope keeps the interpreter alive across
# a Mind update, so the module object can be repaired here, at import, for the
# whole process -- and every future drawer is stamped honestly.
_MIND_ISO_DATE = r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)"
_MIND_SLASH_DATE = r"(?<![\w.-])(\d{1,2})/(\d{1,2})/(\d{2,4})(?![\w.-])"


def patch_miner_date_regexes(miner_mod=None) -> None:
    """Give `mempalace.miner` the repaired `_ISO_DATE_RE` / `_SLASH_DATE_RE`.

    `miner_mod` defaults to the imported `mempalace.miner`; a palaceless body
    (no miner installed) is not an error -- there is nothing to repair, so the
    ImportError is swallowed. Never raises: a viewer must not fall over because
    of a date pattern.
    """
    if miner_mod is None:
        try:
            import mempalace.miner as miner_mod
        except ImportError as e:                # no miner here: nothing to repair
            log.debug("no mempalace.miner to patch: %s", e)
            return
    try:
        miner_mod._ISO_DATE_RE = re.compile(_MIND_ISO_DATE)
        miner_mod._SLASH_DATE_RE = re.compile(_MIND_SLASH_DATE)
    except Exception as e:                      # a stub module without __setattr__
        log.warning("miner date regexes left unpatched: %s", e)


patch_miner_date_regexes()


@contextlib.contextmanager
def _ro(path: Path):
    """A read-only connection that is CLOSED on exit (sqlite3's own context
    manager only commits — on Windows the open handle would pin the file)."""
    with palace_io.LOCK:
        db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=5.0)
        try:
            yield db
        finally:
            db.close()


def _chroma_db(palace_path: str) -> Path:
    return Path(palace_path) / "chroma.sqlite3"


def _meta_join(alias: str, key: str) -> str:
    return (f" JOIN embedding_metadata {alias} ON {alias}.id = e.id"
            f" AND {alias}.key = '{key}'")


# ── the architecture ───────────────────────────────────────────────────────

def overview(palace_path: str, kg_path: str | None = None) -> dict:
    """Wings, rooms and halls with drawer counts, plus the knowledge graph."""
    out = {"total": 0, "wings": [], "rooms": [], "halls": [], "kg": knowledge(kg_path)}
    db_path = _chroma_db(palace_path)
    if not db_path.is_file():
        return out
    sql = ("SELECT w.string_value, r.string_value, COALESCE(h.string_value, '?'), COUNT(*) "
           + _FROM + _meta_join("w", "wing") + _meta_join("r", "room")
           + " LEFT JOIN embedding_metadata h ON h.id = e.id AND h.key = 'hall'"
           + " WHERE c.name = ? GROUP BY 1, 2, 3")
    with _ro(db_path) as db:
        rows = db.execute(sql, (COLLECTION,)).fetchall()
    wings: dict[str, int] = {}
    rooms: dict[tuple, dict] = {}
    halls: dict[str, int] = {}
    for wing, room, hall, n in rows:
        wings[wing] = wings.get(wing, 0) + n
        halls[hall] = halls.get(hall, 0) + n
        r = rooms.setdefault((wing, room), {"wing": wing, "room": room, "count": 0, "halls": {}})
        r["count"] += n
        r["halls"][hall] = n
    out["total"] = sum(wings.values())
    out["wings"] = [{"name": k, "count": v} for k, v in sorted(wings.items(), key=lambda x: -x[1])]
    out["rooms"] = sorted(rooms.values(), key=lambda r: -r["count"])
    out["halls"] = [{"name": k, "count": v} for k, v in sorted(halls.items(), key=lambda x: -x[1])]
    return out


def origin_count(palace_path: str, origin: str) -> int | None:
    """How many drawers were filed with this origin (e.g. `correction`).
    None when there is no palace to count in — unknown is not zero."""
    db_path = _chroma_db(palace_path)
    if not db_path.is_file():
        return None
    sql = ("SELECT COUNT(*) " + _FROM + _meta_join("o", "origin")
           + " WHERE c.name = ? AND o.string_value = ?")
    with _ro(db_path) as db:
        return int(db.execute(sql, (COLLECTION, origin)).fetchone()[0])


def taxonomy_counts(
        palace_path: str) -> tuple[int, dict[str, dict[str, int]], dict[str, int]] | None:
    """(total, {wing: {room: n}}, {hall: n}) in ONE GROUP BY — or None.

    The same aggregation `overview()` does, in the shape `palace.taxonomy()`
    prints: one read-only SQLite query (~1-2s on a 190k palace) instead of a
    paged Chroma walk that deserialises every metadata dict in Python. `None`
    means there is no chroma.sqlite3 to read (a mocked collection, an empty
    path), so the caller falls back rather than reporting a palace of zero.
    Bookkeeping rows (_reg_* / sentinel_*) are excluded by _FROM; a missing
    wing, room or hall counts as '?'.
    """
    db_path = _chroma_db(palace_path)
    if not db_path.is_file():
        return None
    sql = ("SELECT COALESCE(w.string_value, '?'), COALESCE(r.string_value, '?'),"
           " COALESCE(h.string_value, '?'), COUNT(*) "
           + _FROM + _meta_left("w", "wing") + _meta_left("r", "room")
           + _meta_left("h", "hall") + " WHERE c.name = ? GROUP BY 1, 2, 3")
    with _ro(db_path) as db:
        rows = db.execute(sql, (COLLECTION,)).fetchall()
    wings: dict[str, dict[str, int]] = {}
    halls: dict[str, int] = {}
    total = 0
    for wing, room_name, hall, n in rows:
        total += n
        per_wing = wings.setdefault(wing, {})
        per_wing[room_name] = per_wing.get(room_name, 0) + n
        halls[hall] = halls.get(hall, 0) + n
    return total, wings, halls


def knowledge(kg_path: str | None) -> dict:
    """Every triple, current and ended, as the graph the viewer draws."""
    out = {"triples": [], "truncated": False}
    if not kg_path or not Path(kg_path).is_file():
        return out
    try:
        with _ro(Path(kg_path)) as db:
            rows = db.execute(
                "SELECT subject, predicate, object, valid_from, valid_to FROM triples"
                " ORDER BY COALESCE(valid_from, '') LIMIT ?", (KG_CAP + 1,)).fetchall()
    except sqlite3.Error as e:
        log.warning("knowledge graph unreadable: %s", e)
        return out
    out["truncated"] = len(rows) > KG_CAP
    out["triples"] = [{"s": s, "p": p, "o": o, "from": vf, "to": vt}
                      for s, p, o, vf, vt in rows[:KG_CAP]]
    return out


# ── one room ───────────────────────────────────────────────────────────────

def _sample(items: list, limit: int) -> list:
    """Evenly spaced sample: the room's whole span of time, not its first N."""
    if len(items) <= limit:
        return items
    step = len(items) / limit
    return [items[int(i * step)] for i in range(limit)]


_AGENT_HEADER = "# agent-filed drawer"


def _frontmatter_end(text: str) -> int:
    """Index just past the closing `---` rule of a leading header block, or -1.

    The delimiter is a line of dashes and nothing else; a body line such as
    `--- and then he left` is prose, not a rule.
    """
    pos = text.find("\n---", 3)
    while pos != -1:
        eol = text.find("\n", pos + 1)
        rule = text[pos + 1:eol if eol != -1 else len(text)].strip()
        if rule and not rule.strip("-").strip():
            return (eol + 1) if eol != -1 else len(text)
        pos = text.find("\n---", pos + 1)
    return -1


def _strip_frontmatter(text: str) -> str:
    """Drop the header the miner writes above a drawer's own text.

    An agent-filed drawer is stored as `# Agent-filed drawer`, its `- filed:` /
    `- wing:` … lines, then a closing `---`; a hand-written note may carry YAML
    frontmatter instead (the same shape without the heading). Neither is the
    memory: a preview, and the reader, start at the body. A document that is
    only a header (nothing follows the rule) is returned whole — it is all the
    drawer has.
    """
    if not text:
        return ""
    stripped = text.lstrip()
    if not (stripped.startswith("---")
            or stripped[:len(_AGENT_HEADER)].lower() == _AGENT_HEADER):
        return stripped
    end = _frontmatter_end(stripped)
    if end == -1:
        return stripped
    body = stripped[end:].lstrip("\r\n")
    return body or stripped


def _meta_for(db: sqlite3.Connection, rowids: list[int], preview: int = 90,
              raw: bool = False) -> dict[int, dict]:
    """Metadata for the given rows; `preview` is the drawer's own text.

    The document column is read a little past the preview so that a drawer's
    header block (which is not the memory) is cut BEFORE the preview is taken —
    otherwise every agent-filed drawer's preview reads "# Agent-filed drawer".
    `raw=True` keeps the newlines (the reader shows the text as it was written)
    instead of collapsing it to one line.
    """
    metas: dict[int, dict] = {r: {} for r in rowids}
    keys = ",".join("?" * len(_META_KEYS))
    for i in range(0, len(rowids), _CHUNK):
        part = rowids[i:i + _CHUNK]
        marks = ",".join("?" * len(part))
        for rid, key, sv, iv, fv in db.execute(
                f"SELECT id, key, string_value, int_value, float_value FROM embedding_metadata"
                f" WHERE id IN ({marks}) AND key IN ({keys})", (*part, *_META_KEYS)):
            metas[rid][key] = unescape(sv) if sv is not None else (iv if iv is not None else fv)
        for rid, text in db.execute(
                f"SELECT id, substr(string_value, 1, {int(preview) + 450})"
                f" FROM embedding_metadata"
                f" WHERE id IN ({marks}) AND key = 'chroma:document'", part):
            body = _strip_frontmatter(unescape(text) or "")
            metas[rid]["preview"] = body if raw else " ".join(body.split())[:int(preview)]
    return metas


def _vectors(col, ids: list[str]) -> dict[str, list[float]]:
    """id -> embedding. Never raises: a room without vectors still renders."""
    out: dict[str, list[float]] = {}
    if col is None:
        return out
    try:
        for i in range(0, len(ids), _CHUNK):
            got = col.get(ids=ids[i:i + _CHUNK], include=["embeddings"])
            embs = got.get("embeddings")
            if embs is None:
                continue
            for did, emb in zip(got.get("ids") or [], embs):
                if emb is not None and len(emb):
                    out[did] = emb
    except Exception as e:
        log.warning("vector read failed (room falls back to hall layout): %s", e)
    return out


def _unit(seed: str, salt: str = "") -> tuple[float, float, float]:
    """A stable point inside the unit ball, derived from an id."""
    h = hashlib.sha256((salt + seed).encode("utf-8")).digest()
    u, v, w = (int.from_bytes(h[i:i + 4], "big") / 2 ** 32 for i in (0, 4, 8))
    theta, phi, rad = 2 * math.pi * u, math.acos(2 * v - 1), w ** (1 / 3)
    return (rad * math.sin(phi) * math.cos(theta), rad * math.sin(phi) * math.sin(theta),
            rad * math.cos(phi))


def project(vectors: list) -> list[tuple[float, float, float]] | None:
    """PCA to 3D, scaled into the unit ball. None when it cannot be computed."""
    if len(vectors) < 4:
        return None
    try:
        import numpy as np
        x = np.asarray(vectors, dtype="float32")
        x = x - x.mean(axis=0)
        u, s, _ = np.linalg.svd(x, full_matrices=False)
        pts = u[:, :3] * s[:3]
        # robust scale: the 98th percentile sits on the shell, outliers clamp to it
        norms = np.linalg.norm(pts, axis=1)
        scale = float(np.percentile(norms, 98)) or 1.0
        pts = pts / scale
        over = np.linalg.norm(pts, axis=1, keepdims=True).clip(min=1.0)
        return [tuple(float(v) for v in p) for p in (pts / over)]
    except Exception as e:
        log.warning("projection failed (room falls back to hall layout): %s", e)
        return None


def _hall_layout(drawers: list[dict]) -> None:
    """No vectors: gather each hall into its own lobe of the room."""
    for d in drawers:
        cx, cy, cz = _unit(d["hall"], "hall:")
        px, py, pz = _unit(d["id"])
        d["p"] = [round(cx * .55 + px * .45, 4), round(cy * .55 + py * .45, 4),
                  round(cz * .55 + pz * .45, 4)]


# A content_date outside these years is not believed: the miner used to read a
# hyphenated version slug ("release-1-28-74") as a slash date and file 1974, and
# ONE such drawer drags a corridor's span and the palace's month axis decades
# out of place. A drawer with an implausible content_date is dated by its
# filed_at instead (see _date_of and _DATE).
MIN_YEAR, MAX_YEAR = "2000", "2035"

# …and a plausible year is not enough on its own: 2013 sits inside the window and
# still belongs to a 2026 drawer (that is the version-slug bug wearing a
# believable year). So a content_date is also held against the day the drawer was
# filed. The lead is generous because content is legitimately back-dated (imported
# letters, archives); the lag is one year because a memory cannot be newer than
# the day it was filed by more than a rounding of the calendar.
MAX_CONTENT_LEAD_YEARS = 5   # content_date may precede the filed year by this much
MAX_CONTENT_LAG_YEARS = 1    # ...and follow it by this much


def _plausible_year(date: str) -> bool:
    """True when `date` starts with a four-digit year a palace could hold."""
    return len(date) >= 4 and date[:4].isdigit() and MIN_YEAR <= date[:4] <= MAX_YEAR


def _trusted_date(content: str, filed: str) -> bool:
    """True when `content` is a date the map believes (see MAX_CONTENT_*).

    The year must be in MIN_YEAR..MAX_YEAR, and — when `filed` carries a year it
    could hold — within MAX_CONTENT_LEAD_YEARS before .. MAX_CONTENT_LAG_YEARS
    after that year. With no usable filed year only the range check applies.
    """
    if not _plausible_year(content):
        return False
    if not _plausible_year(filed):
        return True
    fy, cy = int(filed[:4]), int(content[:4])
    return fy - MAX_CONTENT_LEAD_YEARS <= cy <= fy + MAX_CONTENT_LAG_YEARS


def _date_of(m: dict) -> str:
    """A drawer's day (YYYY-MM-DD): its content_date when it is trusted, else the
    day it was filed."""
    content = str(m.get("content_date") or "")
    filed = str(m.get("filed_at") or "")
    return (content if _trusted_date(content, filed) else filed)[:10]


def _public(did: str, m: dict) -> dict:
    src = str(m.get("source_file") or "")
    return {
        "id": did,
        "hall": m.get("hall") or "?",
        "status": m.get("lifecycle_status") or "active",
        "date": _date_of(m),
        "source": src.replace("\\", "/").rsplit("/", 1)[-1],
        "preview": m.get("preview", ""),
        "superseded_by": m.get("superseded_by") or "",
    }


def room(palace_path: str, wing: str, room_name: str, col=None, limit: int = ROOM_LIMIT) -> dict:
    """The drawers of one room, positioned by their vectors."""
    out = {"wing": wing, "room": room_name, "count": 0, "shown": 0, "layout": "hall",
           "drawers": []}
    db_path = _chroma_db(palace_path)
    if not db_path.is_file():
        return out
    limit = max(1, min(int(limit), ROOM_LIMIT))
    sql = ("SELECT e.id, e.embedding_id " + _FROM + _meta_join("w", "wing")
           + _meta_join("r", "room")
           + " WHERE c.name = ? AND w.string_value = ? AND r.string_value = ? ORDER BY e.id")
    with _ro(db_path) as db:
        rows = db.execute(sql, (COLLECTION, wing, room_name)).fetchall()
        out["count"] = len(rows)
        rows = _sample(rows, limit)
        metas = _meta_for(db, [r[0] for r in rows])
    drawers = [_public(did, metas.get(rid, {})) for rid, did in rows]
    vecs = _vectors(col, [d["id"] for d in drawers])
    with_vec = [d for d in drawers if d["id"] in vecs]
    # Four vectors are the minimum for a 3-space: with fewer, the position is
    # noise. A drawer the vector read missed is not a reason to throw away the
    # PCA for the whole room — it takes a hall-layout place beside its kin.
    pts = project([vecs[d["id"]] for d in with_vec]) if len(with_vec) >= 4 else None
    if pts:
        out["layout"] = "vectors"
        for d, p in zip(with_vec, pts):
            d["p"] = [round(v, 4) for v in p]
        missing = [d for d in drawers if d["id"] not in vecs]
        if missing:
            _hall_layout(missing)
    else:
        _hall_layout(drawers)
    out["shown"] = len(drawers)
    out["drawers"] = drawers
    return out


# ── the headings, and the palace month by month ────────────────────────────

# a drawer's date: its content_date metadata when it carries a trusted one,
# else its filed_at; the first ten characters, so YYYY-MM-DD (aliases `cd` /
# `fd` below). Trusted is exactly _trusted_date's rule: a year in
# MIN_YEAR..MAX_YEAR, and — when filed_at carries an in-range year — no more
# than MAX_CONTENT_LEAD_YEARS before .. MAX_CONTENT_LAG_YEARS after that year.
_CD_YEAR = "COALESCE(substr(cd.string_value, 1, 4), '')"
_FD_YEAR = "COALESCE(substr(fd.string_value, 1, 4), '')"
_DATE = ("COALESCE(NULLIF(CASE WHEN " + _CD_YEAR + f" BETWEEN '{MIN_YEAR}' AND '{MAX_YEAR}'"
         " AND (" + _FD_YEAR + f" NOT BETWEEN '{MIN_YEAR}' AND '{MAX_YEAR}'"
         f" OR CAST({_CD_YEAR} AS INTEGER)"
         f" BETWEEN CAST({_FD_YEAR} AS INTEGER) - {MAX_CONTENT_LEAD_YEARS}"
         f" AND CAST({_FD_YEAR} AS INTEGER) + {MAX_CONTENT_LAG_YEARS})"
         " THEN substr(cd.string_value, 1, 10) END, ''),"
         " NULLIF(substr(fd.string_value, 1, 10), ''))")


def _meta_left(alias: str, key: str) -> str:
    """A metadata join for a key a drawer may not carry at all."""
    return (f" LEFT JOIN embedding_metadata {alias} ON {alias}.id = e.id"
            f" AND {alias}.key = '{key}'")


def _dates() -> str:
    return _meta_left("cd", "content_date") + _meta_left("fd", "filed_at")


def _month(date: str | None) -> str:
    """The YYYY-MM of a date, or '' when the value is not a date."""
    m = (date or "")[:7]
    return m if len(m) == 7 and m[4] == "-" and m[:4].isdigit() and m[5:].isdigit() else ""


def _month_span(first: str, last: str) -> list[str]:
    """Every YYYY-MM from the first to the last inclusive -- gaps included."""
    y, m = int(first[:4]), int(first[5:7])
    ly, lm = int(last[:4]), int(last[5:7])
    out = []
    while (y, m) <= (ly, lm):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def corridors(palace_path: str) -> list[dict]:
    """Every heading drawers were filed under, with its span and its rooms.
    Drawers with no (or an empty) corridor belong to no heading."""
    db_path = _chroma_db(palace_path)
    if not db_path.is_file():
        return []
    span_sql = ("SELECT co.string_value, COUNT(*), MIN(" + _DATE + "), MAX(" + _DATE + ") "
                + _FROM + _meta_join("co", "corridor") + _dates()
                + " WHERE c.name = ? AND co.string_value <> '' GROUP BY 1")
    rooms_sql = ("SELECT co.string_value, COALESCE(w.string_value, '?'),"
                 " COALESCE(r.string_value, '?'), COUNT(*) "
                 + _FROM + _meta_join("co", "corridor")
                 + _meta_left("w", "wing") + _meta_left("r", "room")
                 + " WHERE c.name = ? AND co.string_value <> '' GROUP BY 1, 2, 3")
    with _ro(db_path) as db:
        span_rows = db.execute(span_sql, (COLLECTION,)).fetchall()
        room_rows = db.execute(rooms_sql, (COLLECTION,)).fetchall()
    heads = {name: {"name": name, "count": n, "first": first or "", "last": last or "",
                    "rooms": []}
             for name, n, first, last in span_rows}
    for name, wing, room_name, n in room_rows:
        if name in heads:
            heads[name]["rooms"].append({"wing": wing, "room": room_name, "count": n})
    out = sorted(heads.values(), key=lambda h: (-h["count"], h["name"]))
    for h in out:
        h["rooms"].sort(key=lambda r: (-r["count"], r["wing"], r["room"]))
    return out


def corridor(palace_path: str, name: str, limit: int = 200) -> dict:
    """One heading's drawers, in the order they happened (sampled to `limit`)."""
    out = {"name": name, "count": 0, "shown": 0, "drawers": []}
    db_path = _chroma_db(palace_path)
    if not db_path.is_file() or not name:
        return out
    limit = max(1, min(int(limit), CORRIDOR_LIMIT))
    sql = ("SELECT e.id, e.embedding_id, " + _DATE + " "
           + _FROM + _meta_join("co", "corridor") + _dates()
           + " WHERE c.name = ? AND co.string_value = ? ORDER BY 3, e.id")
    with _ro(db_path) as db:
        rows = db.execute(sql, (COLLECTION, name)).fetchall()
        out["count"] = len(rows)
        rows = _sample(rows, limit)
        metas = _meta_for(db, [r[0] for r in rows])
    drawers = []
    for rid, did, date in rows:
        m = metas.get(rid, {})
        d = _public(did, m)
        d.update({"wing": m.get("wing") or "?", "room": m.get("room") or "?",
                  "corridor": m.get("corridor") or "", "date": date or ""})
        drawers.append(d)
    out["shown"] = len(drawers)
    out["drawers"] = drawers
    return out


def timeline(palace_path: str) -> dict:
    """The palace month by month: what each room gained, gaps included."""
    out = {"months": [], "rooms": []}
    db_path = _chroma_db(palace_path)
    if not db_path.is_file():
        return out
    sql = ("SELECT w.string_value, r.string_value, substr(" + _DATE + ", 1, 7), COUNT(*) "
           + _FROM + _meta_left("w", "wing") + _meta_left("r", "room") + _dates()
           + " WHERE c.name = ? GROUP BY 1, 2, 3")
    with _ro(db_path) as db:
        rows = db.execute(sql, (COLLECTION,)).fetchall()
    cells: dict[tuple, dict] = {}
    seen: set[str] = set()
    for wing, room_name, month, n in rows:
        month = _month(month)
        if not month:
            continue                    # a drawer without a date is left out
        seen.add(month)
        counts = cells.setdefault((wing or "?", room_name or "?"), {})
        counts[month] = counts.get(month, 0) + n
    if not seen:
        return out
    out["months"] = _month_span(min(seen), max(seen))
    for (wing, room_name), counts in sorted(cells.items()):
        out["rooms"].append({"wing": wing, "room": room_name,
                             "counts": [counts.get(m, 0) for m in out["months"]]})
    return out


# ── one drawer, and the way onward ─────────────────────────────────────────

def _rowid(db: sqlite3.Connection, drawer_id: str):
    row = db.execute("SELECT e.id " + _FROM + " WHERE c.name = ? AND e.embedding_id = ?",
                     (COLLECTION, drawer_id)).fetchone()
    return row[0] if row else None


def drawer(palace_path: str, drawer_id: str, col=None, k: int = NEIGHBOURS) -> dict | None:
    """One drawer in full, with its nearest neighbours in the vector index."""
    db_path = _chroma_db(palace_path)
    if not db_path.is_file():
        return None
    with _ro(db_path) as db:
        rid = _rowid(db, drawer_id)
        if rid is None:
            return None
        # the drawer's own words, raw: no whitespace collapsing, so the reader
        # shows the paragraphs and bullets as they were written
        m = _meta_for(db, [rid], preview=TEXT_CAP + 500, raw=True)[rid]
    text = m.pop("preview", "")
    out = _public(drawer_id, m)
    out.update({
        "wing": m.get("wing") or "?", "room": m.get("room") or "?",
        "text": text[:TEXT_CAP], "truncated": len(text) > TEXT_CAP,
        "corridor": m.get("corridor") or "", "origin": m.get("origin") or "",
        "confidence": m.get("confidence"),
        "entities": _entities(m.get("entities")),
        "neighbours": neighbours(palace_path, drawer_id, col, k),
    })
    del out["preview"]
    return out


def _entities(raw) -> list[str]:
    if not raw:
        return []
    try:
        v = json.loads(raw)
        if isinstance(v, list):
            return [str(x) for x in v][:25]
    except (TypeError, ValueError):
        pass
    return [p.strip() for p in str(raw).replace(";", ",").split(",") if p.strip()][:25]


def neighbours(palace_path: str, drawer_id: str, col=None, k: int = NEIGHBOURS) -> list[dict]:
    """The k nearest drawers by vector distance. Empty when the index is unavailable."""
    vec = _vectors(col, [drawer_id]).get(drawer_id)
    if vec is None:
        return []
    try:
        res = col.query(query_embeddings=[list(map(float, vec))], n_results=k + 1,
                        include=["metadatas", "distances", "documents"])
    except Exception as e:
        log.warning("neighbour query failed: %s", e)
        return []
    ids = (res.get("ids") or [[]])[0]
    metas = (res.get("metadatas") or [[]])[0]
    dists = (res.get("distances") or [[]])[0]
    docs = (res.get("documents") or [[]])[0]
    out = []
    for i, did in enumerate(ids):
        if did == drawer_id:
            continue
        m = dict(metas[i] or {}) if i < len(metas) else {}
        m["preview"] = " ".join(((docs[i] if i < len(docs) else "") or "")[:140].split())
        n = _public(did, m)
        n.update({"wing": m.get("wing") or "?", "room": m.get("room") or "?",
                  "distance": round(float(dists[i]), 4) if i < len(dists) else None})
        out.append(n)
    return out[:k]


def locate(palace_path: str, ids: list[str], limit: int = 60) -> list[dict]:
    """Where the given drawers are filed — enough to put each on the map.
    Unknown ids are skipped; order follows the request."""
    db_path = _chroma_db(palace_path)
    ids = list(dict.fromkeys(i for i in ids if i))[:limit]
    if not ids or not db_path.is_file():
        return []
    out = []
    with _ro(db_path) as db:
        rows = [(_rowid(db, did), did) for did in ids]
        metas = _meta_for(db, [r for r, _ in rows if r is not None], preview=140)
    for rid, did in rows:
        if rid is None:
            continue
        m = metas.get(rid, {})
        n = _public(did, m)
        n.update({"wing": m.get("wing") or "?", "room": m.get("room") or "?",
                  "corridor": m.get("corridor") or ""})
        out.append(n)
    return out


def find(palace_path: str, query: str, limit: int = 24) -> list[dict]:
    """Drawers whose text contains the words — lexical, read-only (FTS5)."""
    import re
    # the index is trigram-tokenised: shorter terms can never match
    tokens = re.findall(r"\w{3,}", (query or "").lower())[:16]
    db_path = _chroma_db(palace_path)
    if not tokens or not db_path.is_file():
        return []
    match = " AND ".join('"' + t.replace('"', '""') + '"' for t in tokens)
    sql = ("SELECT e.id, e.embedding_id FROM embedding_fulltext_search f"
           " JOIN embeddings e ON e.id = f.rowid"
           " JOIN segments s ON s.id = e.segment_id JOIN collections c ON c.id = s.collection"
           " WHERE embedding_fulltext_search MATCH ? AND c.name = ?"
           " ORDER BY bm25(embedding_fulltext_search) LIMIT ?")
    try:
        with _ro(db_path) as db:
            rows = db.execute(sql, (match, COLLECTION, max(1, min(int(limit), 60)))).fetchall()
            metas = _meta_for(db, [r[0] for r in rows], preview=140)
    except sqlite3.Error as e:
        log.warning("palace find failed: %s", e)
        return []
    out = []
    for rid, did in rows:
        m = metas.get(rid, {})
        n = _public(did, m)
        n.update({"wing": m.get("wing") or "?", "room": m.get("room") or "?"})
        out.append(n)
    return out
