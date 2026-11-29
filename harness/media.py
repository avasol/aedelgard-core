"""MEDIA IN REPLIES — the mind's own made things, kept inside the mind.

SPEC_media.md §2. Every image, audio or document a tool makes or the mind
receives lands in ``<memory_dir>/media/<kind>s/<file>`` with a line in
``<memory_dir>/media/registry.jsonl``. The registry is append-only JSONL; the
last record for an id wins. Paths are stored RELATIVE to ``<memory_dir>/media``
with ``/`` separators so the whole area travels with an export.

Pure module: ``memory_dir`` is always passed explicitly. Nothing here raises
past a caller except the documented ``ValueError`` for bad input.
"""

import base64
import hashlib
import json
import logging
import mimetypes
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger(__name__)

MAX_BYTES = 10 * 1024 * 1024

_KINDS = {"image": "images", "audio": "audios", "document": "documents"}
_DOC_TYPES = {"text/plain", "text/markdown", "application/pdf"}
_ORIGINS = {"made", "received", "imported"}
_ID_RE = re.compile(r"^[0-9a-f]{32}$|^[0-9a-f]{64}$")
_MARKER_RE = re.compile(r"\[media:([0-9a-f]{32}|[0-9a-f]{64})\]")
_NAME_RE = re.compile(r"[^A-Za-z0-9._-]")

_IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
_ATTACHMENT_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "audio/mpeg": ".mp3",
    "audio/wav": ".wav",
    "audio/ogg": ".ogg",
    "video/mp4": ".mp4",
    "application/pdf": ".pdf",
    "text/plain": ".txt",
}
_EXT_BY_TYPE = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/gif": "gif",
    "image/webp": "webp",
    "application/pdf": "pdf",
    "text/plain": "txt",
    "text/markdown": "md",
}


def attachment_name(name, media_type) -> str:
    """A name with a suffix its receiver can open, from the record's media_type.

    Pure and never raises. An empty/None name becomes ``"file"``. The canonical
    suffix comes from an explicit table first (platform ``mimetypes`` differ,
    notably on Windows), then ``mimetypes.guess_extension``. When the name
    already carries an accepted suffix it is returned unchanged; otherwise the
    canonical suffix is appended. Unknown/None type -> the name is unchanged."""
    try:
        base = name if isinstance(name, str) and name else "file"
        canonical = _ATTACHMENT_EXT.get(media_type)
        if canonical is None:
            if not isinstance(media_type, str) or not media_type:
                return base
            try:
                canonical = mimetypes.guess_extension(media_type, strict=False)
            except Exception:
                canonical = None
            if not canonical:
                return base
        accepted = {canonical.lower()}
        try:
            accepted.update(
                ext.lower()
                for ext in mimetypes.guess_all_extensions(media_type, strict=False)
                if isinstance(ext, str)
            )
        except Exception:
            pass
        if media_type == "image/jpeg":
            accepted.update({".jpeg", ".jpe"})
        suffix = os.path.splitext(base)[1]
        if suffix.lower() in accepted:
            return base
        return base + canonical
    except Exception:
        return name if isinstance(name, str) else "file"


def _media_root(memory_dir) -> Path:
    return Path(memory_dir) / "media"


def _sanitize_name(name: str) -> str:
    name = _NAME_RE.sub("_", str(name or ""))
    name = name.replace("..", "_")
    name = name.strip("._") or "file"
    return name[:80]


def _stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")


def _next_ts(memory_dir) -> str:
    """A timestamp strictly greater than the last registry record's ``ts``.

    Records written in a quick loop can otherwise share a timestamp, which
    breaks ``query`` paging; bump one microsecond on a tie."""
    now = datetime.now(timezone.utc)
    last = None
    for row in _read_registry(memory_dir):
        ts = row.get("ts")
        if isinstance(ts, str):
            last = ts
    if last:
        try:
            prev = datetime.fromisoformat(last)
            if prev.tzinfo is None:
                prev = prev.replace(tzinfo=timezone.utc)
            if now <= prev:
                now = prev + timedelta(microseconds=1)
        except Exception:
            pass
    return now.isoformat()


def sha_of(data) -> str:
    """The id of the bytes: SHA-256 hex, 64 lowercase characters."""
    return hashlib.sha256(bytes(data)).hexdigest()


def _append_record(memory_dir, record: dict) -> None:
    root = _media_root(memory_dir)
    root.mkdir(parents=True, exist_ok=True)
    with (root / "registry.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


def _read_registry(memory_dir) -> list:
    root = _media_root(memory_dir)
    try:
        text = (root / "registry.jsonl").read_text(encoding="utf-8")
    except Exception:
        return []
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except Exception:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _last_by_id(memory_dir) -> dict:
    """Last record per id wins; tombstones are kept as-is."""
    out = {}
    for row in _read_registry(memory_dir):
        mid = row.get("id")
        if isinstance(mid, str):
            out[mid] = row
    return out


def _default_caption(kind, media_type, size) -> str:
    kb = max(1, int(size) // 1024)
    return f"{kind}, {media_type}, {kb} KB"


def _clean_caption(caption, kind, media_type, size) -> str:
    text = str(caption or "").strip()
    if not text:
        text = _default_caption(kind, media_type, size)
    return text[:500]


_GEN_KEYS = ("tool", "backend", "model", "size")


def _clean_generator(generator):
    """Keep only the known keys with str values; empty → None."""
    if not isinstance(generator, dict):
        return None
    out = {}
    for key in _GEN_KEYS:
        val = generator.get(key)
        if isinstance(val, str) and val:
            out[key] = val
    return out or None


def _clean_based_on(based_on):
    """A bare 32/64-hex id, with or without the ``[media:…]`` wrapper."""
    if not isinstance(based_on, str):
        return None
    text = based_on.strip()
    match = _MARKER_RE.fullmatch(text)
    if match:
        return match.group(1)
    if _ID_RE.match(text):
        return text
    return None


def register_bytes(memory_dir, data, kind, media_type, name, source="",
                   caption="", prompt=None, origin="made", generator=None,
                   based_on=None, revised_prompt=None) -> dict:
    """Write ``data`` under ``<memory_dir>/media/<kind>s/`` and append a record."""
    if kind not in _KINDS:
        raise ValueError(f"unknown media kind {kind!r} (expected image, audio or document)")
    if origin not in _ORIGINS:
        raise ValueError(f"unknown media origin {origin!r}")
    if kind == "document" and media_type not in _DOC_TYPES:
        raise ValueError(f"unsupported document media type {media_type!r}")
    if not isinstance(data, (bytes, bytearray)):
        raise ValueError("media data must be bytes")
    data = bytes(data)
    if len(data) > MAX_BYTES:
        raise ValueError(
            f"media is {len(data)} bytes — over the {MAX_BYTES} byte limit"
        )
    media_id = sha_of(data)

    existing = _last_by_id(memory_dir).get(media_id)
    if existing is not None and not existing.get("deleted"):
        rel = existing.get("path")
        if isinstance(rel, str) and rel and (_media_root(memory_dir) / rel).is_file():
            return existing

    safe = _sanitize_name(name)
    # The content-hash prefix keeps two distinct blobs registered in the same
    # second under the same name from overwriting each other on disk.
    filename = f"{_stamp()}_{media_id[:8]}_{safe}"
    rel = f"{_KINDS[kind]}/{filename}"
    root = _media_root(memory_dir)
    dest = root / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    record = {
        "id": media_id,
        "kind": kind,
        "media_type": media_type,
        "name": filename,
        "path": rel,
        "ts": _next_ts(memory_dir),
        "source": source,
        "size": len(data),
        "origin": origin,
        "caption": _clean_caption(caption, kind, media_type, len(data)),
    }
    keep_prompts = settings(memory_dir).get("keep_prompts")
    if prompt and keep_prompts:
        record["prompt"] = prompt
    if revised_prompt and keep_prompts:
        record["revised_prompt"] = revised_prompt
    gen = _clean_generator(generator)
    if gen:
        record["generator"] = gen
    parent = _clean_based_on(based_on)
    if parent:
        record["based_on"] = parent
    _append_record(memory_dir, record)
    mirror(memory_dir, record)
    return record


def register_file(memory_dir, src_path, kind, media_type, name=None, source="",
                  caption="", prompt=None, origin="made", generator=None,
                  based_on=None, revised_prompt=None) -> dict:
    """Copy an existing file into the media store."""
    src = Path(src_path)
    data = src.read_bytes()
    if name is None:
        name = src.name
    return register_bytes(memory_dir, data, kind, media_type, name, source=source,
                          caption=caption, prompt=prompt, origin=origin,
                          generator=generator, based_on=based_on,
                          revised_prompt=revised_prompt)


def get(memory_dir, media_id):
    """Return the last registry record for ``media_id`` with an ``abs_path``,
    or ``None`` if the id is malformed, unknown, deleted, escapes the media
    area, or its file is missing."""
    if not isinstance(media_id, str) or not _ID_RE.match(media_id):
        return None
    record = _last_by_id(memory_dir).get(media_id)
    if record is None or record.get("deleted"):
        return None
    root = _media_root(memory_dir)
    rel = record.get("path")
    if not isinstance(rel, str) or not rel:
        return None
    try:
        abs_path = (root / rel).resolve()
        abs_path.relative_to(root.resolve())
    except Exception:
        return None
    if not abs_path.is_file():
        return None
    out = dict(record)
    out["abs_path"] = str(abs_path)
    return out


def delete(memory_dir, media_id, by="person") -> bool:
    """Remove the file and append a tombstone. Unknown/malformed → False."""
    if not isinstance(media_id, str) or not _ID_RE.match(media_id):
        return False
    record = _last_by_id(memory_dir).get(media_id)
    if record is None or record.get("deleted"):
        return False
    root = _media_root(memory_dir)
    rel = record.get("path")
    if isinstance(rel, str) and rel:
        try:
            abs_path = (root / rel).resolve()
            abs_path.relative_to(root.resolve())
            if abs_path.is_file():
                abs_path.unlink()
        except Exception:
            pass
    _append_record(memory_dir, {
        "id": media_id,
        "deleted": True,
        "ts": datetime.now(timezone.utc).isoformat(),
        "by": by,
    })
    return True


_ANNOTATE_FIELDS = ("channel", "turn", "brain", "day")


def _annotate(memory_dir, media_id, **fields):
    """Merge allowed fields into the current record.

    Returns ``(record, changed)``. When nothing actually changes the registry
    and mirror are left untouched and ``changed`` is ``False``. Unknown or
    deleted ids → ``(None, False)``. Never raises."""
    try:
        if not isinstance(media_id, str) or not _ID_RE.match(media_id):
            return None, False
        record = _last_by_id(memory_dir).get(media_id)
        if record is None or record.get("deleted"):
            return None, False
        merged = dict(record)
        changed = False
        for key in _ANNOTATE_FIELDS:
            val = fields.get(key)
            if not isinstance(val, str) or not val:
                continue
            if merged.get(key):
                continue
            merged[key] = val
            changed = True
        if not changed:
            return record, False
        _append_record(memory_dir, merged)
        mirror(memory_dir, merged)
        return merged, True
    except Exception as exc:
        log.warning("media annotate failed: %s", exc)
        return None, False


def annotate(memory_dir, media_id, **fields) -> dict:
    """Append a full copy of the current record merged with the allowed fields.

    Only ``channel``/``turn``/``brain``/``day`` (str values) are honoured; an
    existing non-empty value is never overwritten (first turn wins). Unknown or
    deleted ids → ``None``. Re-writes the mirror sidecar only when something
    changed. Never raises."""
    return _annotate(memory_dir, media_id, **fields)[0]


def annotate_turn(memory_dir, ids, channel, turn, brain) -> int:
    """Annotate each id whose record has ``origin == "made"``; count changes."""
    try:
        if not isinstance(ids, (list, tuple)):
            return 0
        changed = 0
        for media_id in ids:
            record = get(memory_dir, media_id)
            if record is None or record.get("origin") != "made":
                continue
            _, did_change = _annotate(memory_dir, media_id, channel=channel,
                                      turn=turn, brain=brain)
            if did_change:
                changed += 1
        return changed
    except Exception as exc:
        log.warning("media annotate_turn failed: %s", exc)
        return 0


def _query_haystack(record) -> str:
    parts = []
    for key in ("caption", "prompt", "revised_prompt", "name", "source"):
        val = record.get(key)
        if isinstance(val, str):
            parts.append(val)
    gen = record.get("generator")
    if isinstance(gen, dict):
        for key in ("model", "backend"):
            val = gen.get(key)
            if isinstance(val, str):
                parts.append(val)
    return "\n".join(parts).lower()


def query(memory_dir, kind=None, origin=None, q=None, before=None, limit=60) -> dict:
    """The timeline query: live records newest first, filtered and paged."""
    try:
        limit = int(limit)
    except Exception:
        limit = 60
    limit = max(1, min(200, limit))
    rows = []
    for record in _last_by_id(memory_dir).values():
        if record.get("deleted"):
            continue
        if kind is not None and record.get("kind") != kind:
            continue
        if origin is not None and record.get("origin") != origin:
            continue
        ts = str(record.get("ts") or "")
        if before is not None and not (ts < str(before)):
            continue
        if q:
            needle = str(q).lower()
            if needle not in _query_haystack(record):
                continue
        rows.append(record)
    rows.sort(key=lambda r: str(r.get("ts") or ""), reverse=True)
    more = len(rows) > limit
    rows = rows[:limit]
    items = public_list(rows)
    next_before = items[-1]["ts"] if (more and items) else None
    return {"items": items, "next_before": next_before, "count": len(items)}


def settle_turn(memory_dir, messages, start_idx) -> int:
    """Replace made-image blocks with one-line references, in place.

    Only ``tool_result`` blocks whose list content holds both an image block and
    a text part with a ``[media:<id>]`` marker of a registered record are
    touched. Returns how many image blocks were replaced. Never raises."""
    try:
        if not isinstance(messages, list):
            return 0
        try:
            start = int(start_idx)
        except Exception:
            start = 0
        if start < 0:
            start = 0
        replaced = 0
        for msg in messages[start:]:
            if not isinstance(msg, dict):
                continue
            content = msg.get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_result":
                    continue
                inner = block.get("content")
                if not isinstance(inner, list):
                    continue
                has_image = any(
                    isinstance(p, dict) and p.get("type") == "image" for p in inner)
                if not has_image:
                    continue
                record = None
                for part in inner:
                    if not isinstance(part, dict) or part.get("type") != "text":
                        continue
                    for mid in find_markers(part.get("text")):
                        rec = get(memory_dir, mid)
                        if rec is not None:
                            record = rec
                            break
                    if record is not None:
                        break
                if record is None:
                    continue
                text = ref_text(record)
                for i, part in enumerate(inner):
                    if isinstance(part, dict) and part.get("type") == "image":
                        inner[i] = {"type": "text", "text": text}
                        replaced += 1
        return replaced
    except Exception as exc:
        log.warning("media settle_turn failed: %s", exc)
        return 0


def list_records(memory_dir, kind=None, limit=200) -> list:
    """Live records, newest first, each with a ``file_missing`` flag."""
    try:
        limit = int(limit)
    except Exception:
        limit = 200
    limit = max(1, min(500, limit))
    root = _media_root(memory_dir)
    rows = []
    for record in _last_by_id(memory_dir).values():
        if record.get("deleted"):
            continue
        if kind is not None and record.get("kind") != kind:
            continue
        rel = record.get("path")
        missing = True
        if isinstance(rel, str) and rel:
            try:
                abs_path = (root / rel).resolve()
                abs_path.relative_to(root.resolve())
                missing = not abs_path.is_file()
            except Exception:
                missing = True
        out = dict(record)
        out["file_missing"] = missing
        rows.append(out)
    rows.sort(key=lambda r: str(r.get("ts") or ""), reverse=True)
    return rows[:limit]


def marker(media_id) -> str:
    return f"[media:{media_id}]"


def find_markers(text) -> list:
    """Ids in order of first appearance, de-duplicated. Tolerant of non-str."""
    if not isinstance(text, str):
        return []
    seen = []
    for match in _MARKER_RE.finditer(text):
        mid = match.group(1)
        if mid not in seen:
            seen.append(mid)
    return seen


def collect_from_messages(messages) -> list:
    """Ids in first-appearance order, de-duplicated, from the ``tool_result``
    blocks of ``messages`` only. Tolerant of None/garbage."""
    if not isinstance(messages, list):
        return []
    seen = []
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            inner = block.get("content")
            if isinstance(inner, str):
                for mid in find_markers(inner):
                    if mid not in seen:
                        seen.append(mid)
            elif isinstance(inner, list):
                for part in inner:
                    if not isinstance(part, dict) or part.get("type") != "text":
                        continue
                    for mid in find_markers(part.get("text")):
                        if mid not in seen:
                            seen.append(mid)
    return seen


def public_list(records) -> list:
    """Public shape for the wire: no filesystem paths, ever."""
    out = []
    for rec in records or []:
        if not isinstance(rec, dict):
            continue
        mid = rec.get("id")
        if not mid:
            continue
        ts = rec.get("ts")
        item = {
            "id": mid,
            "kind": rec.get("kind"),
            "media_type": rec.get("media_type"),
            "name": rec.get("name"),
            "url": f"/api/media/{mid}",
            "caption": rec.get("caption"),
            "size": rec.get("size"),
            "ts": ts,
            "origin": rec.get("origin"),
            "day": ts[:10] if isinstance(ts, str) else None,
        }
        for key in ("prompt", "source", "generator", "based_on",
                    "revised_prompt", "channel", "turn", "brain"):
            if rec.get(key):
                item[key] = rec[key]
        out.append(item)
    return out


def ref_text(record) -> str:
    """The mind's view of a record: one line of text."""
    rec = record if isinstance(record, dict) else {}
    kind = rec.get("kind")
    media_type = rec.get("media_type")
    size = rec.get("size") or 0
    kb = max(1, int(size) // 1024)
    caption = rec.get("caption") or _default_caption(kind, media_type, size)
    return f"[media:{rec.get('id')}] {kind}, {media_type}, {kb} KB — {caption}"


def settings(memory_dir) -> dict:
    """Mind-wide media settings; defaults when absent or corrupt."""
    path = _media_root(memory_dir) / "settings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("keep_prompts"), bool):
            return {"keep_prompts": data["keep_prompts"]}
    except Exception:
        pass
    return {"keep_prompts": True}


def set_settings(memory_dir, keep_prompts=True) -> None:
    """Write settings atomically. Non-bool → ValueError."""
    if not isinstance(keep_prompts, bool):
        raise ValueError("keep_prompts must be a bool")
    root = _media_root(memory_dir)
    root.mkdir(parents=True, exist_ok=True)
    path = root / "settings.json"
    fd, tmp = tempfile.mkstemp(dir=str(root), prefix=".settings-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"keep_prompts": keep_prompts}))
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except Exception:
            pass
        raise


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".mirror-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except Exception:
            pass
        raise


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".mirror-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except Exception:
            pass
        raise


def mirror(memory_dir, record) -> bool:
    """Copy the file to ``$AEDELGARD_MEDIA_MIRROR/<kind>s/<YYYY>/<MM>/<name>``
    with a ``<name>.json`` sidecar of the public fields, both atomically.

    Never raises; any failure logs and returns ``False``."""
    try:
        dest_dir = os.environ.get("AEDELGARD_MEDIA_MIRROR")
        if not dest_dir:
            return False
        dest_root = Path(dest_dir)
        if not dest_root.is_dir():
            return False
        if not isinstance(record, dict):
            return False
        kind = record.get("kind")
        name = record.get("name")
        rel = record.get("path")
        if kind not in _KINDS or not name or not rel:
            return False
        src = _media_root(memory_dir) / rel
        if not src.is_file():
            return False
        ts = record.get("ts")
        year = ts[:4] if isinstance(ts, str) and len(ts) >= 7 else "0000"
        month = ts[5:7] if isinstance(ts, str) and len(ts) >= 7 else "00"
        out_dir = dest_root / _KINDS[kind] / year / month
        _atomic_write_bytes(out_dir / name, src.read_bytes())
        try:
            side = public_list([record])
            payload = side[0] if side else {}
            _atomic_write_text(out_dir / (name + ".json"),
                               json.dumps(payload, ensure_ascii=False))
        except Exception as exc:
            log.warning("media mirror sidecar failed: %s", exc)
        return True
    except Exception as exc:
        log.warning("media mirror failed: %s", exc)
        return False


def _decode_block(block):
    """Return (data, kind, media_type) for a storable block, else None."""
    if not isinstance(block, dict):
        return None
    btype = block.get("type")
    source = block.get("source")
    if not isinstance(source, dict) or source.get("type") != "base64":
        return None
    media_type = source.get("media_type")
    data_b64 = source.get("data")
    if not isinstance(data_b64, str):
        return None
    if btype == "image":
        if media_type not in _IMAGE_TYPES:
            return None
        kind = "image"
    elif btype == "document":
        if media_type != "application/pdf":
            return None
        kind = "document"
    else:
        return None
    try:
        data = base64.b64decode(data_b64, validate=True)
    except Exception:
        return None
    if not data or len(data) > MAX_BYTES:
        return None
    return data, kind, media_type


def _safe_source(source) -> str:
    text = _NAME_RE.sub("_", str(source or ""))
    text = text.replace("..", "_").strip("._")
    return text[:60] or "media"


def _replace_blocks(memory_dir, content, source, origin):
    """Return (new_content, ids) replacing storable blocks with refs."""
    if not isinstance(content, list):
        return content, []
    out = []
    ids = []
    for block in content:
        decoded = _decode_block(block)
        if decoded is None:
            out.append(block)
            continue
        data, kind, media_type = decoded
        ext = _EXT_BY_TYPE.get(media_type, "bin")
        name = f"{_safe_source(source)}.{ext}"
        try:
            rec = register_bytes(memory_dir, data, kind, media_type, name,
                                 source=source, origin=origin)
        except Exception:
            out.append(block)
            continue
        out.append({"type": "text", "text": ref_text(rec)})
        ids.append(rec["id"])
    return out, ids


def ingest_content(memory_dir, content, source):
    """Turn received media blocks into references.

    Returns ``(live, journal, ids)``. ``live`` keeps the original blocks (the
    brain sees them this turn); ``journal`` replaces each stored block with a
    text reference. Never raises; never mutates the input."""
    if not isinstance(content, list):
        return content, content, []
    try:
        live = [dict(b) if isinstance(b, dict) else b for b in content]
    except Exception:
        live = content
    try:
        journal, ids = _replace_blocks(memory_dir, content, source, "received")
    except Exception:
        return live, content, []
    return live, journal, ids


def dehydrate(memory_dir, content, source, origin="imported"):
    """Replace storable blocks in already-history content with references.

    Returns ``(content, ids)``. Never raises; never mutates the input."""
    if not isinstance(content, list):
        return content, []
    try:
        return _replace_blocks(memory_dir, content, source, origin)
    except Exception:
        return content, []


def dehydrate_journal(journal_dir, memory_dir) -> dict:
    """Rewrite every ``*.jsonl`` so inline base64 blocks become references."""
    stats = {"files": 0, "blocks": 0, "bytes_before": 0, "bytes_after": 0}
    jdir = Path(journal_dir)
    if not jdir.is_dir():
        return stats
    for path in sorted(jdir.glob("*.jsonl")):
        try:
            original = path.read_text(encoding="utf-8")
        except Exception:
            continue
        stats["bytes_before"] += len(original.encode("utf-8"))
        stem = path.stem
        changed = False
        blocks = 0
        out_lines = []
        for line in original.splitlines():
            stripped = line.strip()
            if not stripped:
                out_lines.append(line)
                continue
            try:
                item = json.loads(stripped)
            except Exception:
                out_lines.append(line)
                continue
            if not isinstance(item, dict):
                out_lines.append(line)
                continue
            content = item.get("content")
            if not isinstance(content, str):
                out_lines.append(line)
                continue
            try:
                parsed = json.loads(content)
            except Exception:
                out_lines.append(line)
                continue
            if not isinstance(parsed, list):
                out_lines.append(line)
                continue
            new_content, ids = dehydrate(
                memory_dir, parsed, f"journal:{stem}", origin="imported")
            if not ids:
                out_lines.append(line)
                continue
            item = dict(item)
            item["content"] = json.dumps(new_content, ensure_ascii=False)
            meta = item.get("meta")
            if not isinstance(meta, dict):
                meta = {}
            else:
                meta = dict(meta)
            existing = meta.get("media")
            merged = list(existing) if isinstance(existing, list) else []
            for mid in ids:
                if mid not in merged:
                    merged.append(mid)
            meta["media"] = merged
            item["meta"] = meta
            out_lines.append(json.dumps(item, ensure_ascii=False))
            changed = True
            blocks += len(ids)
        if not changed:
            stats["bytes_after"] += len(original.encode("utf-8"))
            continue
        new_text = "\n".join(out_lines)
        if original.endswith("\n"):
            new_text += "\n"
        root = path.parent
        fd, tmp = tempfile.mkstemp(dir=str(root), prefix=".journal-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(new_text)
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except Exception:
                pass
            stats["bytes_after"] += len(original.encode("utf-8"))
            continue
        stats["files"] += 1
        stats["blocks"] += blocks
        stats["bytes_after"] += len(new_text.encode("utf-8"))
    return stats


def sniff(data):
    """Return a media type from magic bytes, or ``None``."""
    if not isinstance(data, (bytes, bytearray)):
        return None
    data = bytes(data)
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "image/gif"
    if len(data) > 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"ID3"):
        return "audio/mpeg"
    if len(data) >= 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0:
        return "audio/mpeg"
    if len(data) > 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav"
    if data.startswith(b"OggS"):
        return "audio/ogg"
    return None


def _main(argv=None) -> int:
    import sys
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) == 3 and argv[0] == "dehydrate":
        stats = dehydrate_journal(argv[1], argv[2])
        print(json.dumps(stats))
        return 0
    print("usage: python -m harness.media dehydrate <journal_dir> <memory_dir>")
    return 2


if __name__ == "__main__":
    raise SystemExit(_main())
