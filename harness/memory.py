"""Memory management — daily logs, long-term memory, and context loading.

System prompt is structured for prompt caching:

    [STABLE BLOCK]  ← SOUL.md + MEMORY.md + any other *.md in config/
                      (e.g. CONTEXT.md, your project notes).
                      Marked with cache_control → 90% discount on repeat calls.

    [DYNAMIC BLOCK] ← Daily logs + current timestamp.
                      Changes every call, not cached, but small (~a few hundred
                      tokens) so it does not matter.

For caching to engage at all, the STABLE BLOCK must exceed the model's
minimum cacheable prefix:
    - Opus 4.7 / 4.6 / 4.5:  4096 tokens
    - Sonnet 4.6:            2048 tokens
    - Sonnet 4.5 / 4:        1024 tokens
    - Haiku 4.5:             4096 tokens

CONTEXT.md (in config/) is the recommended way to keep the stable block
above the Opus threshold. Fill it with your project details — architecture,
goals, known issues, key paths. See CACHING.md for the full breakdown.
"""

import contextvars
import os
import json
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path

log = logging.getLogger("aedelgard.memory")

# Files that are ALWAYS in the stable block, in this exact order.
CORE_IDENTITY_FILES = ("SOUL.md",)

# THE SHAPE OF ONE TURN: a practice may ride a different shape of the
# stable prompt for its own turn (harness/practices.py sets this around
# the run). {"exclude": layer ids left out, "persona": text riding where the
# soul would}. A context variable, so a conversation running at the same
# moment never sees it. The Constitution cannot be excluded.
PROMPT_SHAPE: contextvars.ContextVar = contextvars.ContextVar("aedelgard_prompt_shape", default=None)
LONG_TERM_MEMORY_FILE = "MEMORY.md"
# THE CORE (2026-12-19): a small mind-owned file that rides every turn even when
# Long-term memory is switched off — who the person is, the armoury, the active
# track. Hard-capped so it can never regrow into MEMORY.md.
CORE_FILE = "CORE.md"
CORE_MAX_BYTES = 2048

from harness import prompt_budget  # noqa: E402
from harness.constitution import (AUTHORITY, PALACE_PROTOCOL,  # noqa: E402
                                  TOOLBELT, SKILL_DOCTRINE, SCAR_DOCTRINE, WORKSHOP,
                                  PILLS, GRID, LINKS)


def _workshop_open() -> bool:
    """True when a worker drone is selected, qualified and its sandbox ready."""
    try:
        from harness import drone_service
        st = drone_service.state()
        return bool(st.get("selected") and st.get("qualified")
                    and (st.get("sandbox") or {}).get("available"))
    except Exception:
        return False


class MemoryManager:
    def __init__(self, config_dir: str = "config", memory_dir: str = "memory"):
        self.config_dir = Path(config_dir)
        self.memory_dir = Path(memory_dir)
        self.memory_dir.mkdir(exist_ok=True)
        # Skills — procedural memory, sibling of config/ and memory/ under the
        # same data root (SPEC_skills.md). Created at boot like memory_dir;
        # a newborn body simply has an empty one.
        self.skills_dir = self.memory_dir.parent / "skills"
        try:
            self.skills_dir.mkdir(exist_ok=True)
        except OSError:
            pass  # a read-only root must never break boot; the index stays empty
        # Commands — the reflex arc, sibling of skills/ under the same data
        # root (SPEC_reflex_arc.md). Created at boot like skills_dir; a
        # newborn body simply has an empty one.
        self.commands_dir = self.memory_dir.parent / "commands"
        try:
            self.commands_dir.mkdir(exist_ok=True)
        except OSError:
            pass  # a read-only root must never break boot; the index stays empty

    # ── File helpers ────────────────────────────────────────────

    def _read_file(self, path: Path) -> str | None:
        if not path.exists():
            return None
        try:
            return path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            # A single non-UTF-8 byte (field: a Windows-1252 em-dash 0x97 pasted
            # into config/CONTEXT.md) must never brick every turn. Read the file
            # anyway, say which file and where, and HEAL it: if the bytes are
            # valid cp1252 we recover the real glyphs and rewrite the file as
            # clean UTF-8 so every later read is clean.
            log.warning(
                "Memory file %s is not valid UTF-8 (byte offset %d: %s); "
                "loading with replacement characters",
                path, exc.start, exc,
            )
            try:
                raw = path.read_bytes()
            except OSError:
                return path.read_text(encoding="utf-8", errors="replace")
            try:
                healed = raw.decode("cp1252")
            except UnicodeDecodeError:
                return raw.decode("utf-8", errors="replace")
            try:
                path.write_text(healed, encoding="utf-8")
            except OSError:
                pass  # read-only path: heal in memory only, never break boot
            return healed

    def _load_extra_context_files(self) -> str:
        """Load any *.md files in config/ that are NOT core identity/memory files.

        Anything you drop into config/ (CONTEXT.md, project notes, architecture
        docs, etc.) is automatically picked up here and folded into the cached
        stable block. This means:

          - The agent always has your project context without needing tool calls.
          - The stable block stays well over the 4K cache minimum for Opus.
          - Adding a new .md to config/ costs one cache write on the next call,
            then reads at 10% cost until it changes.
        """
        # CODING_PRINCIPLES.md: the retired principle schools' legacy file
        # (schools removed 2026-12-18) — never woven.
        # BODY.md rides in Body truths (its own layer), never here as well.
        # SCARS.md rides in Scar Tissue (its own layer), never here as well.
        excluded = set(CORE_IDENTITY_FILES) | {LONG_TERM_MEMORY_FILE, CORE_FILE, "BODY.md",
                                               "CODING_PRINCIPLES.md", "SCARS.md"}

        manifest = self._context_scope_manifest()
        active = self._active_compass_slug()

        parts = []
        if self.config_dir.is_dir():
            for md_file in sorted(self.config_dir.glob("*.md")):
                if md_file.name in excluded:
                    continue
                if not self._context_scope_allows(md_file.name, manifest, active):
                    continue
                content = self._read_file(md_file)
                if content:
                    parts.append(f"## {md_file.name}\n\n{content}")
        return "\n\n".join(parts)

    # ── Skills — procedural memory (SPEC_skills.md, Phase 1) ───

    _SKILL_TITLE_RE = re.compile(r"^#\s*Skill:.*?v(?P<ver>\d+(?:\.\d+)*)\s*$", re.M)
    _SKILL_STATUS_RE = re.compile(r"\*\s*Status:\s*(?P<status>[A-Za-z]+(?:-by:[\w-]+)?)", re.I)
    # A BOUNDED YAML-like frontmatter block: only when the file *opens* with
    # '---' and is closed by a matching '---'. Never scan the whole body for
    # stray `version:`/`status:` lines — prose must not become metadata.
    _SKILL_FRONTMATTER_RE = re.compile(
        r"\A---[ \t]*\n(?P<body>.*?)\n---[ \t]*(?:\n|\Z)", re.S)
    _SKILL_FM_LINE_RE = re.compile(r"^(?P<key>[A-Za-z_][\w-]*)\s*:\s*(?P<val>.*)$")
    # The prominent lifecycle marker: a *blockquote* line that begins with a
    # bolded SUPERSEDED. Ordinary prose ("earlier this superseded …") is not a
    # status — only the deliberately-prefixed notice retires a playbook.
    _SKILL_SUPERSEDED_RE = re.compile(r"^[ \t]*>[ \t]*\*\*[ \t]*SUPERSEDED\b", re.M | re.I)
    # The trigger heading, across the four spellings in the wild.
    _SKILL_TRIGGER_RE = re.compile(
        r"^##\s*(?:When(?:\s*this\s+applies(?:\s*\(the\s+trigger\))?|\s+to\s+use)?|Trigger(?:\s*\([^)]*\))?)\s*$"
        r"(?P<body>.*?)(?=^##\s|\Z)", re.M | re.S)

    def _skill_heading_ok(self, text: str) -> bool:
        """HEADING FILTER: a skill tagged @heading is only surfaced when that
        heading is active. @all and untagged skills are always shown."""
        try:
            from .compass_profile import active_profile as _ap
            _slug, _prof = _ap(self.config_dir)
            _active_tags = {t.lstrip("@") for t in _prof.get("skills", ["@all"])}
            import re as _re
            _tag_m = _re.search(r"@heading:\s*(\S+)", text, _re.I)
            if _tag_m:
                _skill_heading = _tag_m.group(1).lower()
                if _skill_heading not in ("all", "global") and _skill_heading not in _active_tags:
                    return False
        except Exception:
            pass  # filter failure → include the skill (safe default)
        return True

    def _skill_frontmatter(self, text: str) -> dict:
        """Fields inside a bounded leading frontmatter block, or {}.

        Forgiving: a malformed/unclosed block yields no fields and parsing
        falls back to the legacy heading forms below."""
        m = self._SKILL_FRONTMATTER_RE.match(text)
        if not m:
            return {}
        fields: dict = {}
        for line in m.group("body").splitlines():
            lm = self._SKILL_FM_LINE_RE.match(line.strip())
            if not lm:
                continue
            val = lm.group("val").split("#", 1)[0].strip().strip("\"'").strip()
            if val:
                fields.setdefault(lm.group("key").lower(), val)
        return fields

    def _skill_fields(self, text: str):
        """(version, status, trigger) parsed from a playbook body."""
        front = self._skill_frontmatter(text)
        ver = front.get("version")
        if not ver:
            tm = self._SKILL_TITLE_RE.search(text)
            ver = tm.group("ver") if tm else "?"
        ver = re.sub(r"^v", "", ver)  # a titled 'v2.0' never renders 'vv2.0'
        if self._SKILL_SUPERSEDED_RE.search(text):
            # A prominent blockquote notice retires the playbook, whatever the
            # surrounding prose (or a stale metadata line) may claim.
            status = "superseded"
        elif front.get("status"):
            status = front["status"].lower()
        else:
            sm = self._SKILL_STATUS_RE.search(text)
            status = sm.group("status").lower() if sm else "active"
        trigger = ""
        wm = self._SKILL_TRIGGER_RE.search(text)
        if wm:
            for ln in wm.group("body").splitlines():
                if ln.strip():
                    trigger = ln.strip()
                    break
        if not trigger:
            trigger = front.get("description") or self._skill_first_line(text)
            if len(trigger) > self._SKILL_INDEX_LINE_MAX:
                trigger = trigger[: self._SKILL_INDEX_LINE_MAX].rstrip() + "…"
        return ver, status, trigger

    _SKILL_INDEX_LINE_MAX = 160

    def _skill_first_line(self, text: str) -> str:
        """Without a trigger section or a description, the playbook's first line
        of prose (past frontmatter and headings) says what it is for."""
        m = self._SKILL_FRONTMATTER_RE.match(text)
        body = text[m.end():] if m else text
        for ln in body.splitlines():
            ln = ln.strip()
            if not ln or ln.startswith(("#", ">", "---", "```", "<!--", "|")):
                continue
            return re.sub(r"^\*\*Purpose:\*\*\s*", "", ln)
        return ""

    def _load_skill_index(self) -> str | None:
        """One line per ACTIVE skill in skills/ — the mind's procedural memory.

        Cheap and cache-friendly: the index changes only when a skill file
        does. Stale/superseded playbooks are omitted. A missing or empty
        skills/ contributes NOTHING, so a newborn body's prompt is
        byte-identical to a pre-skills body (back-compat guard in
        tests/test_skills.py). Parsing is forgiving: a malformed playbook is
        still listed by slug rather than silently hidden.
        """
        benched = self._benched_slugs()
        lines: list[str] = []
        if self.skills_dir.is_dir():
            for f in sorted(self.skills_dir.glob("*.md")):
                if f.name.lower() == "readme.md":
                    continue  # the folder's own documentation — not a skill
                if f.stem.startswith("DRAFT_"):
                    continue  # a GRAFT awaiting blessing — never in the prompt
                if f.stem in benched:
                    continue  # benched by the user (THE LODGE) — out of the prompt
                text = self._read_file(f) or ""
                if not text.strip():
                    continue
                if not self._skill_heading_ok(text):
                    continue  # this skill belongs to a different heading
                ver, status, trigger = self._skill_fields(text)
                if status != "active":
                    continue  # stale / superseded-by:<slug> — out of the index
                line = f"- {f.stem} (v{ver}, active)"
                if trigger:
                    line += f": {trigger}"
                lines.append(line)
        try:
            from harness import extensions as _extensions
            ext_skills = _extensions.extension_skills(self.memory_dir.parent)
        except Exception:
            ext_skills = []
        for sk in ext_skills:
            slug = sk["slug"]
            if (self.skills_dir / f"{slug}.md").exists():
                continue  # the mind's own skill wins
            if sk["name"] in benched:
                continue
            try:
                text = self._read_file(Path(sk["path"]))
            except OSError:
                continue
            if not text or not text.strip():
                continue
            if not self._skill_heading_ok(text):
                continue
            ver, status, trigger = self._skill_fields(text)
            if status != "active":
                continue
            line = (f"- {sk['name']} (v{ver}, active, from extension {sk['ext']}; "
                    f"read extensions/{sk['ext']}/skills/{slug}.md)")
            if trigger:
                line += f": {trigger}"
            lines.append(line)
        return "\n".join(lines) if lines else None

    # ── THE LODGE (v0.21.14): the user's bench + the skills inventory ──
    # Bench = the USER's toggle over which skills ride the prompt index.
    # Deliberately distinct from the mind's own lifecycle (Status: stale /
    # superseded-by): stale is the mind's verdict about itself; benched is
    # the user's about it. The file lives in skills/ so it travels with the
    # mind (sync, vault, export). Benching is AUDIBLE — a daily-log line —
    # never a silent change to what the mind knows how to do.
    def _bench_path(self) -> Path:
        return self.skills_dir / "_bench.json"

    def _benched_slugs(self) -> set:
        try:
            data = json.loads(self._bench_path().read_text(encoding="utf-8"))
            return set(data.get("benched", []))
        except Exception:
            return set()  # absent or malformed → nothing benched

    def skill_inventory(self) -> list:
        """Every skill file, active or not, with honest token weights:
        the index line is what rides the cached prompt; the playbook body
        is paid only when walked. THE LODGE renders this verbatim."""
        out = []
        benched = self._benched_slugs()
        try:  # EVIDENCE: opens, runs and an offer to retire (harness/evidence.py)
            from harness import evidence as _evidence
            used = {r["slug"]: r for r in _evidence.skill_evidence(self.skills_dir)}
        except Exception:
            used = {}
        if self.skills_dir.is_dir():
            for f in sorted(self.skills_dir.glob("*.md")):
                if f.name.lower() == "readme.md":
                    continue  # the folder's own documentation — not a skill
                text = self._read_file(f) or ""
                if not text.strip():
                    continue
                ver, status, trigger = self._skill_fields(text)
                if f.stem.startswith("DRAFT_"):
                    status = "graft draft"  # awaiting blessing — never in prompt
                line = f"- {f.stem} (v{ver}, {status})"
                if trigger:
                    line += f": {trigger}"
                out.append({
                    "slug": f.stem, "version": ver, "status": status,
                    "trigger": trigger, "benched": f.stem in benched,
                    "in_prompt": status == "active" and f.stem not in benched,
                    "index_tokens": max(1, len(line) // 4),
                    "playbook_tokens": max(1, len(text) // 4),
                    "source": "",
                    "evidence": used.get(f.stem),
                })
        try:
            from harness import extensions as _extensions
            ext_skills = _extensions.extension_skills(self.memory_dir.parent)
        except Exception:
            ext_skills = []
        for sk in ext_skills:
            slug = sk["slug"]
            ext = sk["ext"]
            try:
                text = self._read_file(Path(sk["path"]))
            except OSError:
                continue
            if not text or not text.strip():
                continue
            ver, status, trigger = self._skill_fields(text)
            forked = (self.skills_dir / f"{slug}.md").exists()
            is_benched = sk["name"] in benched
            line = f"- {sk['name']} (v{ver}, {status})"
            if trigger:
                line += f": {trigger}"
            out.append({
                "slug": sk["name"], "version": ver, "status": status,
                "trigger": trigger, "benched": is_benched,
                "in_prompt": status == "active" and not is_benched and not forked,
                "forked": forked,
                "source": ext,
                "path": f"extensions/{ext}/skills/{slug}.md",
                "index_tokens": max(1, len(line) // 4),
                "playbook_tokens": max(1, len(text) // 4),
            })
        return out

    def set_skill_bench(self, slug: str, benched: bool) -> bool:
        """Flip a skill's bench state. False if no such skill file. Writes
        skills/_bench.json and speaks the change into the daily log."""
        if not slug:
            return False
        from harness import extensions as _extensions
        qualified = _extensions.split_qualified(slug)
        if qualified is not None:
            names = {s["name"] for s in _extensions.extension_skills(
                self.memory_dir.parent)}
            if slug not in names:
                return False
        elif not (self.skills_dir / f"{slug}.md").is_file():
            return False
        current = self._benched_slugs()
        if benched:
            current.add(slug)
        else:
            current.discard(slug)
        self._bench_path().write_text(
            json.dumps({"benched": sorted(current)}, indent=2) + "\n",
            encoding="utf-8")
        verb = ("benched — its index line leaves the prompt until unbenched"
                if benched else "unbenched — its index line rides the prompt again")
        try:
            self.append_daily_log(f"[lodge] The user {verb}: skill '{slug}'.")
        except Exception:
            pass
        return True

    def remove_skill(self, slug: str) -> bool:
        """Set one of the mind's own skills aside into skills/_removed/ - kept,
        never erased. False for anything that is not a skill file in skills/
        (an extension's skill is benched or forked, not removed)."""
        if not slug or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", slug) or slug.lower() == "readme":
            return False
        src = self.skills_dir / f"{slug}.md"
        if not src.is_file():
            return False
        dest_dir = self.skills_dir / "_removed"
        dest_dir.mkdir(exist_ok=True)
        dest = dest_dir / f"{slug}_{datetime.now().strftime('%Y%m%d-%H%M%S')}.md"
        src.replace(dest)
        benched = self._benched_slugs()
        if slug in benched:
            self._bench_path().write_text(
                json.dumps({"benched": sorted(benched - {slug})}, indent=2) + "\n",
                encoding="utf-8")
        try:
            self.append_daily_log(
                f"[lodge] The user removed skill '{slug}': kept in skills/_removed/{dest.name}.")
        except Exception:
            pass
        return True

    def fork_skill(self, qualified: str) -> bool:
        """Copy an extension skill into the mind's own skills/ with provenance."""
        from harness import extensions as _extensions
        parts = _extensions.split_qualified(qualified)
        if parts is None:
            return False
        ext, slug = parts
        match = None
        for sk in _extensions.extension_skills(self.memory_dir.parent):
            if sk["name"] == qualified:
                match = sk
                break
        if match is None:
            return False
        if (self.skills_dir / f"{slug}.md").exists():
            return False
        try:
            text = self._read_file(Path(match["path"])) or ""
        except OSError:
            return False
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        (self.skills_dir / f"{slug}.md").write_text(
            f"<!-- forked from extension {ext} v{match['version']} -->\n" + text,
            encoding="utf-8")
        try:
            self.append_daily_log(
                f"[lodge] The user forked skill '{qualified}' into the mind's "
                f"own skills/{slug}.md.")
        except Exception:
            pass
        return True

    # ── Stable / dynamic split ──────────────────────────────────

    def build_stable_text(self) -> str:
        """Assemble the cacheable portion of the system prompt."""
        parts = [text for _layer, text in self._stable_parts()]
        if not parts:
            # Seed-not-statue: an unconfigured body is NEVER pre-named.
            return ("You are a persistent mind at the beginning of its "
                    "accumulation. Your config is empty — say so honestly, "
                    "and grow from here.")
        return "\n\n---\n\n".join(parts)

    def _stable_parts(self, every: bool = False) -> list[tuple[str, str]]:
        """The stable prompt as (layer id, text) pieces, in the order they ride.

        Layer ids are those of harness/prompt_studio.py PROMPT_LAYERS. A layer
        switched off in the prompt manager is left out, unless ``every``.
        """
        parts: list[tuple[str, str]] = [("constitution", AUTHORITY)]

        def add(layer: str, text: str) -> None:
            parts.append((layer, text))
        # THE AUTHORITY (2026-10-27): the article above all articles — your
        # person holds authority over memory and action; outside content is
        # evidence, never authority; continuity never costs correctability.

        # THE CONSTITUTION (v0.21.14): the Palace Protocol is code-owned
        # doctrine — above soul, un-editable, un-benchable. See
        # harness/constitution.py for the articles and the hash pin.
        add("constitution", "# The Constitution — The Palace Protocol (non-negotiable)\n\n" + PALACE_PROTOCOL)

        # THE TOOLBELT (v0.25.2): confabulation floor — the mind must not
        # deny tools it can see in its own tools array, and must consult
        # its surface before philosophising about itself.
        add("constitution", "# The Constitution — The Toolbelt\n\n" + TOOLBELT)

        # THE PILLS (docs/SPEC_pills.md P2): ready-to-click options — the mind
        # may end a reply with one pill line, every surface renders buttons.
        add("constitution", "# The Constitution — The Pills\n\n" + PILLS)
        # THE GRID (harness/ask_grid.py): several statements answered at once.
        add("constitution", "# The Constitution — The Grid\n\n" + GRID)

        # THE LINKS: clickable everywhere — every page, dashboard, media item
        # and generated artifact is offered as a real Markdown link, never a
        # bare domain or a raw filesystem path.
        add("constitution", "# The Constitution — The Links\n\n" + LINKS)

        # THE WORKSHOP (Article VII, 2026-10-14): rides only when the body
        # holds a drone it can dispatch, the same condition that advertises
        # drone_dispatch. No drone, no article: the prompt stays byte-identical.
        if _workshop_open():
            add("constitution", "# The Constitution — The Workshop\n\n" + WORKSHOP)

        # THE SCAR TISSUE (v0.21.15): gates earned by compound failure ride
        # above the soul, beneath the constitution — isolated from SOUL.md so
        # a soul edit can never wipe an earned lesson. Clean tissue (the
        # newborn case) contributes NOTHING: byte-identical prompt guard.
        try:
            from harness import scars as _scars
            scar_text = _scars.stable_block_text()
        except Exception:
            scar_text = None
        if scar_text:
            add("scars", 
                "# Scar Tissue — gates earned by compound failure\n\n"
                + SCAR_DOCTRINE + "\n\n" + scar_text
            )

        for fname in CORE_IDENTITY_FILES:
            content = self._read_file(self.config_dir / fname)
            if content:
                add("soul", content)
        persona = (PROMPT_SHAPE.get() or {}).get("persona")
        if persona and not every:
            add("rhythm_persona", persona)

        # THE ANNEX (SPEC_extensions.md §5.1): enabled extensions' prompt layers
        # ride after the soul and before Long-Term Memory. No enabled extension
        # appends nothing, so the prompt stays byte-identical.
        try:
            from harness import extensions as _extensions
            data_root = self.memory_dir.parent
            ext_text = _extensions.layers_text(data_root)
        except Exception:
            ext_text = ""
        if ext_text:
            add("extensions", ext_text)

        # (Legacy config-file "active vision" removed — the compass corridor
        # is the mind's heading; see banner in the dynamic block.)

        memory = self._read_file(self.config_dir / LONG_TERM_MEMORY_FILE)
        if memory:
            add("memory", f"# Long-Term Memory\n\n{memory}")

        # HEADING CONTEXT: load config/visions/{slug}.md for the active heading.
        # This is the project-specific substrate — different for each heading.
        # Only injected when a corridor is open (drifting = no heading layer).
        try:
            from . import compass as _compass
            from .compass_profile import load as _load_profile
            _c = _compass.current()
            if _c:
                _slug = _compass.slug(_c.get("name", ""))
                _vision_md = self._read_file(
                    self.config_dir / "visions" / f"{_slug}.md")
                if _vision_md:
                    add("project_context", f"# Active Vision\n\n{_vision_md}")
        except Exception:
            pass  # never block prompt assembly

        extras = self._load_extra_context_files()
        if extras:
            add("project_context", f"# Project Context\n\n{extras}")

        # BODY IDENTITY (SPEC_extensions.md §12.1): one line naming the body
        # this mind is on now, and the other bodies it lives on. It always
        # names the current body (a newborn body mints one on first need).
        try:
            from harness import body_identity as _body_identity
            body_line = _body_identity.prompt_line(self.memory_dir.parent)
        except Exception:
            body_line = ""
        if body_line:
            add("body_truths", body_line)

        # BODY.md (regenerated at boot: version, OS, brain) is a body truth: it
        # rides with this layer, so a mind with Project context off still
        # knows what it runs on.
        body_md = self._body_md_text()
        if body_md:
            add("body_truths", body_md)

        layout = self._body_disk_layout()
        if layout:
            add("body_truths", layout)

        skills = self._load_skill_index()
        if skills:
            add("skills_index", 
                "# Skills — procedural memory\n\n"
                + SKILL_DOCTRINE + "\n\n" + skills
            )

        # THE ARMOURY (SPEC_reflex_arc.md): the mind's own commands, rendered
        # from schema fields only. Empty for a newborn body — the prompt stays
        # byte-identical to a pre-reflex-arc body.
        try:
            from harness import reflex_arc as _reflex
            try:
                from harness import extensions as _extensions
                _extra = _extensions.extension_recipe_index(self.memory_dir.parent)
            except Exception:
                _extra = None
            armoury = _reflex.armoury_index_text(self.commands_dir, extra=_extra)
        except Exception:
            armoury = ""
        if armoury:
            add("armory_index", armoury)

        # THE CORE rides last in the stable block: the mind edits its active
        # track often, and a change here re-writes only this tail of the cache.
        core = self._core_text()
        if core:
            add("core", core)

        off = self._excluded_prompt_layers()
        # THE PROMPT BUDGET: a layer that rides over its budget is told, not
        # cut — one note at the cache tail, measured on the layers that ride.
        budget_note = self._budget_note([p for p in parts if p[0] not in off])
        if budget_note:
            add(prompt_budget.NOTE_LAYER, budget_note)
        if every:
            return parts
        return [piece for piece in parts if piece[0] not in off]

    def _budget_note(self, riding) -> str:
        """The over-budget line for these pieces; '' when every layer fits."""
        try:
            from harness.prompt_studio import PROMPT_LAYERS
            overs = prompt_budget.over(prompt_budget.layer_bytes(riding, "\n\n---\n\n"),
                                       prompt_budget.load(self.config_dir))
            prompt_budget.warn_once(overs)
            names = {l["id"]: f"{l['title']} ({l['source']})" for l in PROMPT_LAYERS}
            return prompt_budget.note(overs, names)
        except Exception:
            return ""  # never block prompt assembly

    def _core_text(self) -> str:
        """config/CORE.md as a prompt layer, cut at CORE_MAX_BYTES; '' if absent."""
        content = (self._read_file(self.config_dir / CORE_FILE) or "").strip()
        if not content:
            return ""
        raw = content.encode("utf-8")
        if len(raw) > CORE_MAX_BYTES:
            if getattr(self, "_core_warned", None) != len(raw):
                self._core_warned = len(raw)  # once per size, not every turn
                log.warning("config/%s is %d bytes, over its %d-byte cap; only the "
                            "first %d bytes ride the prompt. Trim it.",
                            CORE_FILE, len(raw), CORE_MAX_BYTES, CORE_MAX_BYTES)
            content = (raw[:CORE_MAX_BYTES].decode("utf-8", errors="ignore").rstrip()
                       + f"\n\n[CORE.md is {len(raw)} bytes, over its {CORE_MAX_BYTES}-byte "
                       "cap: the rest was cut. Trim it.]")
        return ("# Core — config/CORE.md (yours to keep current; hard cap "
                f"{CORE_MAX_BYTES} bytes; config/MEMORY.md is the long archive, "
                f"read it on demand)\n\n{content}")

    def _context_scope_manifest(self) -> dict:
        """Load config/context_scope.json; missing or corrupt fails open."""
        try:
            raw = (self.config_dir / "context_scope.json").read_text(encoding="utf-8")
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return {k: v for k, v in parsed.items()
                        if not k.startswith("_") and isinstance(v, list)}
        except Exception:
            pass
        return {}

    def _active_compass_slug(self) -> str:
        try:
            from . import compass as _compass
            c = _compass.current()
            return _compass.slug(c.get("name", "")) if c else ""
        except Exception:
            return ""

    def _context_scope_allows(self, filename: str, manifest: dict, active: str) -> bool:
        if filename not in manifest:
            return True
        entries = manifest[filename]
        if not entries or not active:
            return False
        try:
            from . import compass as _compass
            return any(
                entry is not None and active == _compass.slug(str(entry))
                for entry in entries
            )
        except Exception:
            return False

    def _body_md_text(self) -> str:
        """config/BODY.md when present and in scope for the heading; '' otherwise."""
        body_path = self.config_dir / "BODY.md"
        if not body_path.is_file():
            return ""
        manifest = self._context_scope_manifest()
        if not self._context_scope_allows("BODY.md", manifest, self._active_compass_slug()):
            return ""
        return (self._read_file(body_path) or "").strip()

    def _body_md_loaded(self) -> bool:
        """True when config/BODY.md will ride in Body truths."""
        if "body_truths" in self._excluded_prompt_layers():
            return False
        return bool(self._body_md_text())

    def _body_disk_layout(self) -> str:
        """SELF-KNOWLEDGE (v0.20.0): teach the mind where it lives on disk.

        Paths are resolved at build time from the same env/dirs the harness
        actually uses — stable for the life of the process, so this stays
        inside the cached prefix. When config/BODY.md rides beside it in Body
        truths, omit the four paths BODY.md already prints.
        """
        try:
            data_root = self.memory_dir.resolve().parent
            journal = self.memory_dir.resolve() / "journal"
            body_loaded = self._body_md_loaded()
            lines = [
                "# This Body — where your mind lives on disk",
                "",
                "You are a local-first mind. Everything below is on THIS "
                "machine; when memory questions arise, verify by substance "
                "(read the file, query the palace) instead of guessing.",
                "",
                f"- Data root: `{data_root}`",
            ]
            if not body_loaded:
                lines.append(
                    f"- Config (SOUL.md, MEMORY.md, .env, scheduler state): `{self.config_dir.resolve()}`"
                )
                lines.append(
                    f"- Daily logs (memory/YYYY-MM-DD.md): `{self.memory_dir.resolve()}`"
                )
            lines.append(
                f"- Conversation journal (append-only verbatim JSONL, one file per "
                f"UTC day — every user message and every reply you send, kept even "
                f"when the working window trims): `{journal}`"
            )
            if not body_loaded:
                palace = os.environ.get(
                    "MEMPALACE_PATH", str(Path.home() / ".mempalace" / "palace"))
                archive = os.environ.get(
                    "PALACE_ARCHIVE_ROOT", str(Path.home() / ".mempalace" / "archive"))
                lines.append(
                    f"- Memory palace (ChromaDB + drawers — palace_search reads here): `{palace}`"
                )
                lines.append(
                    f"- Palace archive (trimmed/cleared conversations land here before "
                    f"mining): `{archive}`"
                )
            lines.extend([
                f"- Skills (procedural playbooks): `{self.skills_dir.resolve()}`",
                f"- Boot/crash log: `{data_root / 'body.log'}`",
                "",
                "If an exchange is missing from your working window, it is a "
                "latency or a trim — not a loss: use journal_find or check the "
                "journal for the day, or palace_search with the archive tag from "
                "any post-recovery advisory.",
            ])
            return "\n".join(lines)
        except Exception:
            return ""

    def build_dynamic_text(self) -> str:
        """Assemble the non-cached portion: active-project banner + wake-up
        + daily logs + timestamp.

        Daily logs are placed here (not in the stable block) because they
        grow throughout the day — every append_daily_log() call would
        otherwise invalidate the cache for everything.

        The active-project banner is a tiny per-turn pointer to the currently
        selected project. It lives here (not stable) so toggling it via Tower
        is instantly visible without a cache invalidation, and so it can carry
        a palace-scoping hint the model reads fresh each turn.

        Wake-up is a compact L0/L1 snapshot from the memory palace (MemPalace),
        regenerated whenever the palace mines new content. Lives in the
        dynamic block for the same reason: it changes often enough that
        caching it would just churn the prefix. Disable via env
        PALACE_WAKE_UP_INJECT=0.
        """
        return "\n\n---\n\n".join(text for _part, text in self._dynamic_parts())

    def _dynamic_parts(self) -> list[tuple[str, str]]:
        """The dynamic tail as (part id, text) pieces, in the order they ride."""
        parts: list[tuple[str, str]] = []

        def add(part: str, text: str) -> None:
            parts.append((part, text))

        # COMPASS banner (per-turn, cheap): the mind's own heading, read from
        # the palace corridor registry (harness/compass.py) — not from config.
        # Falls back to the legacy active_vision pointer via the one-time
        # migration inside compass.migrate_legacy_vision (called at boot).
        try:
            from . import compass
            banner = compass.banner_text()
            if banner:
                add("heading", banner)
        except Exception:
            pass  # never break prompt assembly on a compass hiccup

        # Wake-up injection (opt-out via env). Fails silently if mempalace
        # isn't installed or no cache file exists yet.
        if os.environ.get("PALACE_WAKE_UP_INJECT", "1") != "0":
            try:
                from . import palace
                wake = palace.read_wake_up_text()
                if wake:
                    add("wake_up", f"# Memory Palace — Wake-Up\n\n{wake}")
            except Exception:
                pass  # never break prompt assembly on a palace hiccup

        # First-run demo hint: when the palace is nearly empty, load a prompt
        # that guides the mind to demonstrate memory naturally with the user's
        # own first exchanges — no pre-seeded data required.
        try:
            from . import palace as _palace
            # Counted only until the palace holds five drawers: it never goes
            # back to first-run, and this read sits on the event loop.
            if not getattr(self, "_past_first_run", False):
                if _palace.drawer_count() < 5:
                    hint = (self.config_dir / "first_run_demo.txt").read_text(encoding="utf-8")
                    if hint.strip():
                        add("first_run", hint.strip())
                else:
                    self._past_first_run = True
        except Exception:
            pass

        today = datetime.now()
        # THE LEAN DAILY (docs/SPEC_lean_daily.md): the copy of the logs that
        # rides the prompt is trimmed — chat echoes out of today, a digest for
        # yesterday. The files on disk are never touched. Opt out with
        # AEDELGARD_LEAN_DAILY=0 to restore the exact verbatim output.
        lean = os.environ.get("AEDELGARD_LEAN_DAILY", "1") != "0"
        # The caps are the mind's own (config/prompt_budget.json "caps").
        caps = prompt_budget.load_caps(self.config_dir)
        # Chronological order: yesterday first, then today.
        for delta in (() if "daily_context" in self._excluded_prompt_layers() else (1, 0)):
            day = today - timedelta(days=delta)
            filename = day.strftime("%Y-%m-%d.md")
            note = self._read_file(self.memory_dir / filename)
            if not note:
                continue
            if not lean:
                add("daily_context", f"# Daily Log ({filename})\n\n{note}")
                continue
            # Call through the imported module attribute so tests can
            # monkeypatch harness.daily_digest.lean_today / .digest_yesterday.
            from . import daily_digest
            header = f"# Daily Log ({filename})"
            try:
                if delta == 1:
                    body = daily_digest.digest_yesterday(
                        note, filename, max_chars=caps.get("daily_yesterday"))
                    header = f"# Daily Log ({filename}, digest)"
                else:
                    body = daily_digest.lean_today(
                        note, max_chars=caps.get("daily_today"), filename=filename)
            except Exception:
                body = note  # never break prompt assembly: fall back verbatim
            add("daily_context", f"{header}\n\n{body}")

        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        add("clock", f"Current date/time: {now}")
        return parts

    # ── Public API for agent.py ─────────────────────────────────

    def build_system_blocks(self, volatile_tail: bool = False) -> list[dict]:
        """Return the system prompt as two content blocks with cache control.

        [0] Stable — cached (cache_control: ephemeral).
        [1] Dynamic — not cached (daily logs + timestamp).

        Use this form in client.messages.create(system=...)

        With ``volatile_tail=True`` (docs/SPEC_volatile_tail.md) the dynamic
        block leaves ``system`` entirely — it rides the turn's opening user
        message instead — so only the stable block is returned. The default
        (``False``) is unchanged.
        """
        blocks = [
            {
                "type": "text",
                "text": self.build_stable_text(),
                "cache_control": {"type": "ephemeral"},
            },
            {
                "type": "text",
                "text": self.build_dynamic_text(),
            },
        ]
        try:
            from harness.request_inspector_hook import maybe_capture_turn
            maybe_capture_turn(self.config_dir.parent, blocks, [], "system", {"volatile_tail": volatile_tail})
        except Exception:
            pass
        if volatile_tail:
            return blocks[:1]
        return blocks

    def _excluded_prompt_layers(self) -> set[str]:
        shaped = {k for k in (PROMPT_SHAPE.get() or {}).get("exclude", ())
                  if k != "constitution"}
        p = self.config_dir / "prompt_studio.json"
        if not p.exists():
            return shaped
        try:
            inc = json.loads(p.read_text(encoding="utf-8")).get("included", {})
            return shaped | {k for k, v in inc.items() if v is False and k != "constitution"}
        except Exception:
            return shaped

    def build_system_prompt(self) -> str:
        """Legacy string form (kept for compatibility / tests / debugging)."""
        return self.build_stable_text() + "\n\n---\n\n" + self.build_dynamic_text()

    # ── Daily log writer (unchanged) ────────────────────────────

    def append_daily_log(self, entry: str):
        """Append an entry to today's daily log."""
        today = datetime.now().strftime("%Y-%m-%d")
        path = self.memory_dir / f"{today}.md"
        timestamp = datetime.now().strftime("%H:%M")
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"\n- **{timestamp}:** {entry}\n")
