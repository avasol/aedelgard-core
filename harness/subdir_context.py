"""Progressive Subdirectory Context Discovery (adapted from NousResearch/hermes-agent, MIT License).

As the mind navigates into subdirectories of a project via `read_file` or `run_shell`,
discovers local context files (`AGENTS.override.md`, `AGENTS.md`, `CLAUDE.md`, `.cursorrules`)
and appends them once per session to the tool result — zero system-prompt mutation,
100% prompt-cache preservation.

Safety invariants:
1. Symlink containment: the resolved hint file must stay inside the resolved project
   root (`resolved.is_relative_to(project_root)`), blocking `sub/AGENTS.md -> ~/.aws/credentials`.
2. Secret-file deny-list: refuses `.env`, `.env.*`, `.pem`, `.key`, `.p12`, `.enc`.
3. Threat scanning: runs `harness.threat_scan.first_threat_message(content, scope="context")`
   on discovered hint content so poisoned subdirectory instructions are blocked before
   entering the tool result.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from .threat_scan import first_threat_message

HINT_FILENAMES: tuple[str, ...] = (
    "AGENTS.override.md",
    "AGENTS.md",
    "agents.md",
    "CLAUDE.md",
    "claude.md",
    ".cursorrules",
)

MAX_HINT_CHARS = 16_000
MAX_ANCESTOR_WALK = 5

_EXCLUDED_DIRS = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".tox",
        "dist",
        "build",
    }
)
_BLOCKED_SUFFIXES = (".pem", ".key", ".p12", ".enc")
_CONTAINER_HOMES = frozenset({Path("/home"), Path("/root"), Path("/workspace")})


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _is_secret_target(resolved: Path) -> bool:
    name = resolved.name
    if name == ".env" or name.startswith(".env."):
        return True
    if name.endswith(_BLOCKED_SUFFIXES):
        return True
    return False


def _is_home_like(directory: Path) -> bool:
    try:
        home = Path.home().resolve()
    except Exception:
        home = None
    if home and directory == home:
        return True
    if directory in _CONTAINER_HOMES or directory.parent in _CONTAINER_HOMES:
        return True
    return False


def _find_git_root(start_dir: Path) -> Path | None:
    cur = start_dir
    for _ in range(10):
        if (cur / ".git").exists():
            return cur
        if cur.parent == cur:
            break
        cur = cur.parent
    return None


def _vetted_hint_target(candidate: Path, project_root: Path) -> Path | None:
    try:
        if not candidate.is_file():
            return None
        resolved = candidate.resolve()
        if not resolved.is_relative_to(project_root):
            return None
    except (OSError, RuntimeError, ValueError):
        return None
    if _is_secret_target(resolved):
        return None
    return resolved


def _first_hint_in_dir(directory: Path, project_root: Path) -> tuple[Path, str] | None:
    for fname in HINT_FILENAMES:
        candidate = directory / fname
        target = _vetted_hint_target(candidate, project_root)
        if target is None:
            continue
        try:
            content = target.read_text(encoding="utf-8-sig").strip()
        except (OSError, UnicodeDecodeError):
            continue
        if content:
            return candidate, content
    return None


def _truncate_hint(content: str, rel_path: str) -> str:
    if len(content) <= MAX_HINT_CHARS:
        return content
    half = MAX_HINT_CHARS // 2
    return (
        content[:half]
        + f"\n\n[... {rel_path} truncated at {MAX_HINT_CHARS} chars; use read_file for full text ...]\n\n"
        + content[-half:]
    )


class SubdirectoryContextTracker:
    """Per-session tracker of visited subdirectories and injected hint digests."""

    def __init__(self, working_dir: str | Path | None = None, *, enabled: bool = True):
        self.enabled = enabled
        base = Path(working_dir or os.getcwd()).expanduser()
        try:
            self.working_dir = base.resolve()
        except (OSError, RuntimeError):
            self.working_dir = base
        self._loaded_dirs: set[Path] = {self.working_dir}
        self._loaded_digests: set[str] = set()
        if not _is_home_like(self.working_dir):
            found = _first_hint_in_dir(self.working_dir, self.working_dir)
            if found:
                self._loaded_digests.add(_digest(found[1]))

    def _effective_root(self, target_dir: Path) -> Path | None:
        if not _is_home_like(self.working_dir) and target_dir.is_relative_to(self.working_dir):
            return self.working_dir
        git_root = _find_git_root(target_dir)
        if git_root is not None and not _is_home_like(git_root):
            if git_root not in self._loaded_dirs:
                self._loaded_dirs.add(git_root)
                found = _first_hint_in_dir(git_root, git_root)
                if found:
                    self._loaded_digests.add(_digest(found[1]))
            return git_root
        return None

    def _collect_unseen_dirs(self, target_dir: Path, project_root: Path) -> list[Path]:
        chain: list[Path] = []
        cur = target_dir
        steps = 0
        while cur != project_root and cur.is_relative_to(project_root) and steps < MAX_ANCESTOR_WALK:
            if cur.name in _EXCLUDED_DIRS:
                return []
            chain.append(cur)
            cur = cur.parent
            steps += 1
        chain.reverse()
        return [d for d in chain if d not in self._loaded_dirs]

    def discover_for_path(self, path: str | Path) -> str | None:
        """Return formatted hint block for any newly visited subdirectory of `path`, or None."""
        if not self.enabled:
            return None
        try:
            p = Path(path).expanduser()
            if p.name in HINT_FILENAMES:
                return None
            target_dir = (p if p.is_dir() else p.parent).resolve()
        except (OSError, RuntimeError):
            return None

        project_root = self._effective_root(target_dir)
        if project_root is None or target_dir == project_root:
            return None

        blocks: list[str] = []
        for d in self._collect_unseen_dirs(target_dir, project_root):
            self._loaded_dirs.add(d)
            found = _first_hint_in_dir(d, project_root)
            if not found:
                continue
            hint_path, content = found
            dig = _digest(content)
            if dig in self._loaded_digests:
                continue
            self._loaded_digests.add(dig)
            try:
                rel = hint_path.relative_to(project_root).as_posix()
            except ValueError:
                rel = hint_path.name
            threat_msg = first_threat_message(content, scope="context")
            if threat_msg:
                blocks.append(f"[Subdirectory context blocked in {rel}: {threat_msg}]")
                continue
            trimmed = _truncate_hint(content, rel)
            blocks.append(f"[Subdirectory context discovered: {rel}]\n{trimmed}")

        return ("\n\n" + "\n\n".join(blocks)) if blocks else None


_DEFAULT_TRACKER: SubdirectoryContextTracker | None = None


def get_default_tracker(working_dir: str | Path | None = None) -> SubdirectoryContextTracker:
    global _DEFAULT_TRACKER
    if _DEFAULT_TRACKER is None:
        _DEFAULT_TRACKER = SubdirectoryContextTracker(working_dir=working_dir)
    return _DEFAULT_TRACKER


def reset_default_tracker(working_dir: str | Path | None = None) -> SubdirectoryContextTracker:
    global _DEFAULT_TRACKER
    _DEFAULT_TRACKER = SubdirectoryContextTracker(working_dir=working_dir)
    return _DEFAULT_TRACKER
