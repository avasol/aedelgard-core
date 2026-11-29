"""First-Boot Agent Importer (adapted from NousResearch/hermes-agent, MIT License).

Detects existing local AI agent installations (`~/.hermes`, `~/.claude`,
`~/.cursor`, `~/.codex`, `~/.openclaw`) and offers a previewed, threat-scanned,
idempotent import of their soul/instructions, memories (`MEMORY.md`, `USER.md`),
and skills (`skills/*.md`, `commands/*.md`, `rules/*.md`) into an Aedelgard
data root.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import skill_usage
from .threat_scan import scan_for_threats


@dataclass(frozen=True)
class AgentSourceSpec:
    id: str
    label: str
    dir_candidates: tuple[str, ...]
    soul_files: tuple[str, ...]
    memory_globs: tuple[str, ...]
    skill_globs: tuple[str, ...]


AGENT_SOURCES: tuple[AgentSourceSpec, ...] = (
    AgentSourceSpec(
        id="hermes",
        label="Hermes Agent",
        dir_candidates=(".hermes",),
        soul_files=("SOUL.md",),
        memory_globs=("memories/MEMORY.md", "memories/USER.md", "MEMORY.md", "USER.md"),
        skill_globs=("skills/*.md", "skills/**/*.md"),
    ),
    AgentSourceSpec(
        id="claude-code",
        label="Claude Code",
        dir_candidates=(".claude",),
        soul_files=("CLAUDE.md",),
        memory_globs=("memory/*.md", "projects/*/memory/*.md"),
        skill_globs=("commands/*.md", "skills/*.md", "skills/**/*.md"),
    ),
    AgentSourceSpec(
        id="cursor",
        label="Cursor",
        dir_candidates=(".cursor",),
        soul_files=(".cursorrules",),
        memory_globs=(),
        skill_globs=("rules/*.md", "rules/*.mdc"),
    ),
    AgentSourceSpec(
        id="codex",
        label="Codex CLI",
        dir_candidates=(".codex",),
        soul_files=("AGENTS.md", "instructions.md"),
        memory_globs=("MEMORY.md",),
        skill_globs=("skills/*.md", "skills/**/*.md"),
    ),
    AgentSourceSpec(
        id="openclaw",
        label="OpenClaw",
        dir_candidates=(".openclaw", ".clawdbot"),
        soul_files=("SOUL.md", "IDENTITY.md"),
        memory_globs=("MEMORY.md", "USER.md", "memory/*.md"),
        skill_globs=("skills/*.md", "skills/**/*.md"),
    ),
)

_SOURCES_BY_ID: dict[str, AgentSourceSpec] = {s.id: s for s in AGENT_SOURCES}
_SKIP_SKILL_DIRS = frozenset({"_archived", "_dismissed", ".hub", "retired", "node_modules", ".git"})


def _resolve_source_dir(
    spec: AgentSourceSpec, home_dir: str | Path | None = None, source_dir: str | Path | None = None
) -> Path | None:
    if source_dir is not None:
        p = Path(source_dir).expanduser()
        return p if p.is_dir() else None
    base = Path(home_dir).expanduser() if home_dir is not None else Path.home()
    for rel in spec.dir_candidates:
        cand = base / rel
        if cand.is_dir():
            return cand
    return None


def _read_clean_or_blocked(
    path: Path, base_dir: Path, blocked: list[dict[str, Any]]
) -> str | None:
    try:
        if not path.is_file() or path.is_symlink():
            return None
        text = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None
    if not text:
        return None
    threats = scan_for_threats(text, scope="context")
    if threats:
        try:
            rel = path.relative_to(base_dir).as_posix()
        except ValueError:
            rel = str(path)
        blocked.append({"path": rel, "threats": threats})
        return None
    return text


def _collect_glob_files(base_dir: Path, globs: tuple[str, ...]) -> list[Path]:
    seen: set[Path] = set()
    out: list[Path] = []
    for pattern in globs:
        for p in sorted(base_dir.glob(pattern)):
            if not p.is_file() or p.is_symlink():
                continue
            try:
                rel_parts = p.relative_to(base_dir).parts
            except ValueError:
                continue
            if any(part in _SKIP_SKILL_DIRS for part in rel_parts):
                continue
            if p not in seen:
                seen.add(p)
                out.append(p)
    return out


def preview_import(
    source_id: str,
    *,
    home_dir: str | Path | None = None,
    source_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Inspect an agent home directory and return importable soul, memories, skills, and blocked files."""
    spec = _SOURCES_BY_ID.get(source_id)
    if spec is None:
        return {"ok": False, "error": f"Unknown agent source: {source_id}"}
    sdir = _resolve_source_dir(spec, home_dir=home_dir, source_dir=source_dir)
    if sdir is None:
        return {"ok": False, "error": f"{spec.label} directory not found"}

    blocked: list[dict[str, Any]] = []
    soul_entry: dict[str, str] | None = None
    for sname in spec.soul_files:
        sp = sdir / sname
        text = _read_clean_or_blocked(sp, sdir, blocked)
        if text is not None:
            soul_entry = {"name": sname, "path": sname, "content": text}
            break

    memories: list[dict[str, str]] = []
    for mp in _collect_glob_files(sdir, spec.memory_globs):
        rel = mp.relative_to(sdir).as_posix()
        text = _read_clean_or_blocked(mp, sdir, blocked)
        if text is not None:
            memories.append({"name": mp.name, "path": rel, "content": text})

    skills: list[dict[str, str]] = []
    seen_slugs: set[str] = set()
    for skp in _collect_glob_files(sdir, spec.skill_globs):
        if skp.name.lower() in ("readme.md", "index.md"):
            continue
        slug = skp.stem
        if slug in seen_slugs:
            continue
        text = _read_clean_or_blocked(skp, sdir, blocked)
        if text is not None:
            seen_slugs.add(slug)
            skills.append(
                {"slug": slug, "path": skp.relative_to(sdir).as_posix(), "content": text}
            )

    return {
        "ok": True,
        "source_id": spec.id,
        "label": spec.label,
        "source_dir": str(sdir),
        "soul": soul_entry,
        "memories": memories,
        "skills": skills,
        "blocked": blocked,
    }


def detect_installed_agents(home_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """Return a list of installed external agents under `home_dir` that have importable content."""
    found: list[dict[str, Any]] = []
    for spec in AGENT_SOURCES:
        prev = preview_import(spec.id, home_dir=home_dir)
        if not prev.get("ok"):
            continue
        counts = {
            "soul": 1 if prev.get("soul") else 0,
            "memories": len(prev.get("memories") or []),
            "skills": len(prev.get("skills") or []),
        }
        if sum(counts.values()) > 0:
            found.append(
                {
                    "id": spec.id,
                    "label": spec.label,
                    "path": prev["source_dir"],
                    "counts": counts,
                }
            )
    return found


def _apply_memories(
    config_dir: Path, label: str, source_id: str, memories: list[dict[str, str]]
) -> list[str]:
    if not memories:
        return []
    mem_path = config_dir / "MEMORY.md"
    existing = mem_path.read_text(encoding="utf-8") if mem_path.is_file() else "# MEMORY.md\n"
    imported: list[str] = []
    blocks: list[str] = []
    today = datetime.now(timezone.utc).date().isoformat()
    for item in memories:
        digest = hashlib.sha256(item["content"].encode("utf-8")).hexdigest()[:12]
        marker = f"<!-- imported:{source_id}:{item['path']}:{digest} -->"
        if marker in existing:
            continue
        blocks.append(
            f"### {item['path']} ({label}, {today})\n{marker}\n{item['content']}\n"
        )
        imported.append(item["path"])
    if blocks:
        sep = "\n" if existing.endswith("\n") else "\n\n"
        header = f"## Imported from {label}\n\n" if f"## Imported from {label}" not in existing else ""
        mem_path.write_text(existing + sep + header + "\n".join(blocks), encoding="utf-8")
    return imported


def run_import(
    source_id: str,
    data_root: str | Path,
    *,
    home_dir: str | Path | None = None,
    source_dir: str | Path | None = None,
    overwrite_soul: bool = False,
    include_skills: bool = True,
    include_memories: bool = True,
) -> dict[str, Any]:
    """Import clean soul, memories, and skills from `source_id` into `data_root`."""
    prev = preview_import(source_id, home_dir=home_dir, source_dir=source_dir)
    if not prev.get("ok"):
        return prev

    root = Path(data_root).expanduser()
    config_dir = root / "config"
    skills_dir = root / "skills"
    config_dir.mkdir(parents=True, exist_ok=True)
    skills_dir.mkdir(parents=True, exist_ok=True)

    soul_written: str | None = None
    soul = prev.get("soul")
    if soul:
        target_soul = config_dir / "SOUL.md"
        if not target_soul.exists() or overwrite_soul:
            target_soul.write_text(soul["content"] + "\n", encoding="utf-8")
            soul_written = str(target_soul)
        else:
            sidecar_soul = config_dir / f"SOUL.imported-{source_id}.md"
            sidecar_soul.write_text(soul["content"] + "\n", encoding="utf-8")
            soul_written = str(sidecar_soul)

    memories_imported: list[str] = []
    if include_memories:
        memories_imported = _apply_memories(
            config_dir, prev["label"], source_id, prev.get("memories") or []
        )

    skills_imported: list[str] = []
    skipped: list[str] = []
    if include_skills:
        for sk in prev.get("skills") or []:
            dest = skills_dir / f"{sk['slug']}.md"
            if dest.exists() and not overwrite_soul:
                skipped.append(sk["slug"])
                continue
            dest.write_text(sk["content"] + "\n", encoding="utf-8")
            skill_usage.record_skill_patch(skills_dir, sk["slug"])
            skills_imported.append(sk["slug"])

    return {
        "ok": True,
        "source_id": source_id,
        "label": prev["label"],
        "soul_written": soul_written,
        "memories_imported": memories_imported,
        "skills_imported": skills_imported,
        "skipped": skipped,
        "blocked": prev.get("blocked") or [],
    }
