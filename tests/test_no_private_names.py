"""Descent hygiene: no private operator, client, project, or personal identifier
ships anywhere inside the repository — code, comments, templates, docs, or tests.

Forbidden tokens are stored as SHA-256 digests in packaging/forbidden_strings.txt
so the repository never carries private names or account IDs in plaintext (even
inside its own test suite, which worker drones read).
"""
import ast
import hashlib
import io
import os
import re
import subprocess
import sys
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCAN = ["harness", "tower", "discord_bot", "packaging/common", "relay"]

_TOKEN_RE = re.compile(r"/[a-z0-9._-]+/[a-z0-9._-]+|[a-z0-9]+(?:[._-][a-z0-9]+)+|[a-z0-9]+")


def _forbidden_hashes() -> set[str]:
    hashes = set()
    p = ROOT / "packaging" / "forbidden_strings.txt"
    if not p.exists():
        # A public export leaves the guard set behind (.gitattributes
        # export-ignore): unsalted hashes of short names and account ids can be
        # guessed, so the list itself is private.
        pytest.skip("the private-names guard set is not part of a public export")
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip().lower()
        if line.startswith("sha256:") and len(line) == 71:
            hashes.add(line[7:])
    assert len(hashes) >= 15, "forbidden_strings.txt must carry the SHA-256 guard set"
    return hashes


def test_the_guard_set_never_leaves_in_an_export():
    """`git archive` (how a public snapshot is cut) must leave the guard set out."""
    attrs = (ROOT / ".gitattributes").read_text(encoding="utf-8").splitlines()
    assert "packaging/forbidden_strings.txt export-ignore" in [a.strip() for a in attrs]


def _tokens_in(text: str) -> set[str]:
    low = text.lower()
    out = set()
    for m in _TOKEN_RE.finditer(low):
        tok = m.group(0)
        out.add(tok)
        if any(sep in tok for sep in (".", "-", "_", "/")):
            for part in re.split(r"[.\-_/]+", tok):
                if part:
                    out.add(part)
    return out


def _has_forbidden(text: str, hashes: set[str]) -> str | None:
    for tok in _tokens_in(text):
        h = hashlib.sha256(tok.encode("utf-8")).hexdigest()
        if h in hashes:
            return f"sha256:{h[:12]}"
    return None


def _files():
    yield ROOT / "main.py"
    for d in SCAN:
        base = ROOT / d
        if base.is_dir():
            yield from base.rglob("*.py")


def test_no_private_names_in_shipped_strings():
    hashes = _forbidden_hashes()
    hits = []
    for p in _files():
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for n in ast.walk(tree):
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                hit = _has_forbidden(n.value, hashes)
                if hit:
                    hits.append(f"{p.relative_to(ROOT)}:{n.lineno} ({hit})")
    assert not hits, "private token in shipped strings: " + ", ".join(hits)


def test_shipped_templates_clean():
    hashes = _forbidden_hashes()
    for p in (ROOT / "tower").rglob("*"):
        if p.suffix in (".html", ".js", ".css") and p.is_file():
            txt = p.read_text(encoding="utf-8", errors="replace")
            hit = _has_forbidden(txt, hashes)
            assert not hit, f"{p.relative_to(ROOT)} carries forbidden token {hit}"


def test_no_private_names_in_shipped_comments():
    """The Mind ships as Python SOURCE (the S3 mind zip), so comments reach
    every user's disk too, even though they never reach the bytecode."""
    hashes = _forbidden_hashes()
    rel_path = ROOT / "packaging" / "release.py"
    if rel_path.exists():
        rel_src = rel_path.read_text(encoding="utf-8")
        node = next(n for n in ast.walk(ast.parse(rel_src))
                    if isinstance(n, ast.Assign)
                    and getattr(n.targets[0], "id", "") == "MIND_ONLY_PACKAGING_COMMON_FILES")
        MIND_ONLY_PACKAGING_COMMON_FILES = ast.literal_eval(node.value)
    else:
        MIND_ONLY_PACKAGING_COMMON_FILES = None
    hits = []
    for p in _files():
        rel = p.relative_to(ROOT).parts
        if (MIND_ONLY_PACKAGING_COMMON_FILES is not None
                and rel[:2] == ("packaging", "common")
                and p.name not in MIND_ONLY_PACKAGING_COMMON_FILES):
            continue
        src = p.read_text(encoding="utf-8")
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type == tokenize.COMMENT:
                hit = _has_forbidden(tok.string, hashes)
                if hit:
                    hits.append(f"{p.relative_to(ROOT)}:{tok.start[0]} ({hit})")
    assert not hits, "private token in shipped comments: " + ", ".join(hits)


_SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "dist", "build", ".venv", "venv", "debug"}
_SKIP_SUFFIXES = (".png", ".ico", ".woff2", ".ttf", ".pyc", ".enc", ".zip", ".tar", ".gz")


def _find_git_root(start: Path) -> Path | None:
    """Walk upward from *start* to find the enclosing git repository root.

    Stops before the user's home directory or filesystem root so invoking pytest
    from ``$HOME`` or ``/tmp`` never mistakes an ambient directory for a repo.
    """
    home = Path.home().resolve()
    cur = start.resolve()
    for candidate in (cur, *cur.parents):
        if candidate == home or candidate == candidate.parent:
            return None
        if (candidate / ".git").exists():
            return candidate
    return None


def _external_target_root(
    cwd: Path | None = None,
    env_target: str | None = None,
) -> Path | None:
    """Resolve an external target repo when this guard is run outside ``ROOT``.

    Precedence:
    1. Explicit ``NO_PRIVATE_NAMES_TARGET`` env var (or *env_target* argument).
    2. Enclosing git repo of *cwd* (default ``Path.cwd()``) when *cwd* lies
       outside ``ROOT`` and the discovered repo does not contain ``ROOT``.
    3. ``None`` during normal in-repo runs inside ``aedelgard-body`` or when
       invoked from a non-repo ambient directory like ``/tmp`` or ``$HOME``.
    """
    raw = env_target if env_target is not None else os.environ.get("NO_PRIVATE_NAMES_TARGET")
    if raw and raw.strip():
        return Path(raw.strip()).expanduser().resolve()

    cur = (cwd if cwd is not None else Path.cwd()).resolve()
    try:
        cur.relative_to(ROOT)
        return None
    except ValueError:
        pass

    git_root = _find_git_root(cur)
    if git_root is None or git_root == ROOT:
        return None
    try:
        ROOT.relative_to(git_root)
        return None
    except ValueError:
        return git_root


def _iter_repo_files(target: Path) -> list[Path]:
    """Return candidate text files in *target*.

    For git repositories, uses ``git ls-files -co --exclude-standard -z`` so
    tracked and new uncommitted files are always scanned while gitignored
    artifacts (datasets, virtualenvs, run outputs) are skipped cleanly.
    """
    if (target / ".git").exists():
        try:
            proc = subprocess.run(
                ["git", "-C", str(target), "ls-files", "-co", "--exclude-standard", "-z"],
                capture_output=True,
                check=True,
                timeout=30,
            )
            paths = []
            for raw in proc.stdout.split(b"\x00"):
                if not raw:
                    continue
                p = target / raw.decode("utf-8", errors="surrogateescape")
                if p.is_file():
                    paths.append(p)
            return sorted(paths)
        except (OSError, subprocess.SubprocessError):
            pass

    out = []
    for p in sorted(target.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(target)
        if any(part in _SKIP_DIRS for part in rel.parts):
            continue
        out.append(p)
    return out


def scan_target_repo(target: Path, hashes: set[str]) -> tuple[int, list[str]]:
    """Scan all non-binary UTF-8 files in *target* against *hashes*.

    Returns ``(scanned_file_count, hits)``. Raises ``FileNotFoundError`` if
    *target* is not an existing directory so a mistyped path can never pass.
    """
    if not target.is_dir():
        raise FileNotFoundError(f"S004 target directory does not exist: {target}")
    scanned = 0
    hits: list[str] = []
    for p in _iter_repo_files(target):
        if p.suffix.lower() in _SKIP_SUFFIXES:
            continue
        rel = p.relative_to(target)
        if any(part in _SKIP_DIRS for part in rel.parts):
            continue
        try:
            txt = p.read_text(encoding="utf-8")
        except Exception:
            continue
        scanned += 1
        hit = _has_forbidden(txt, hashes)
        if hit:
            hits.append(f"{rel.as_posix()} ({hit})")
    return scanned, hits


def test_entire_repo_clean_of_forbidden_tokens():
    """Every tracked text file in the repo (including docs, specs, packaging,
    scripts, and tests) must be free of forbidden private/client/infra tokens."""
    hashes = _forbidden_hashes()
    hits = []
    for p in sorted(ROOT.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(ROOT)
        if any(part in _SKIP_DIRS for part in rel.parts):
            continue
        if p.suffix in _SKIP_SUFFIXES:
            continue
        try:
            txt = p.read_text(encoding="utf-8")
        except Exception:
            continue
        hit = _has_forbidden(txt, hashes)
        if hit:
            hits.append(f"{rel} ({hit})")
    assert not hits, "private token in repo files: " + ", ".join(hits)


def test_external_target_repo_clean_of_forbidden_tokens():
    """When invoked from another git repo's CWD (or with NO_PRIVATE_NAMES_TARGET),
    scan that target repo too — never silently return green on ROOT alone."""
    target = _external_target_root()
    if target is None:
        return
    hashes = _forbidden_hashes()
    scanned, hits = scan_target_repo(target, hashes)
    assert scanned > 0, f"S004 external target scan matched 0 files in {target}"
    assert not hits, f"private token in external repo {target}: " + ", ".join(hits)


def test_external_target_scoping_and_detection(tmp_path):
    """Regression guard: CWD repo-scope resolution and forbidden-token detection
    must catch leaks in an external repo without false-scanning ambient dirs."""
    # Inside ROOT -> no external target.
    assert _external_target_root(cwd=ROOT, env_target="") is None
    assert _external_target_root(cwd=ROOT / "tests", env_target="") is None

    # Non-git directory outside ROOT -> no accidental ambient scan.
    non_repo = tmp_path / "ambient_dir"
    non_repo.mkdir()
    assert _external_target_root(cwd=non_repo, env_target="") is None

    # External git repository -> resolves from repo root and nested subdirs.
    ext_repo = tmp_path / "ext_repo"
    (ext_repo / ".git").mkdir(parents=True)
    sub = ext_repo / "docs" / "nested"
    sub.mkdir(parents=True)
    (ext_repo / "README.md").write_text("clean public text\n", encoding="utf-8")

    assert _external_target_root(cwd=ext_repo, env_target="") == ext_repo.resolve()
    assert _external_target_root(cwd=sub, env_target="") == ext_repo.resolve()
    # Explicit env override works even when CWD is ROOT.
    assert _external_target_root(cwd=ROOT, env_target=str(ext_repo)) == ext_repo.resolve()

    # Synthetic hash set (zero real private names in test source).
    sentinel_hash = hashlib.sha256(b"syntheticprivatetoken").hexdigest()
    scanned, hits = scan_target_repo(ext_repo, {sentinel_hash})
    assert scanned >= 1
    assert hits == []

    # Introducing a forbidden token is caught with exact relative path.
    (sub / "leak.md").write_text("notes mentioning SyntheticPrivateToken here\n", encoding="utf-8")
    scanned2, hits2 = scan_target_repo(ext_repo, {sentinel_hash})
    assert scanned2 >= 2
    assert len(hits2) == 1
    assert hits2[0].startswith("docs/nested/leak.md (sha256:")


if __name__ == "__main__":
    raw_arg = sys.argv[1] if len(sys.argv) > 1 else None
    target_dir = (
        Path(raw_arg).expanduser().resolve()
        if raw_arg
        else (_external_target_root() or ROOT)
    )
    guard_hashes = _forbidden_hashes()
    n_scanned, found_hits = scan_target_repo(target_dir, guard_hashes)
    if n_scanned == 0:
        print(f"S004 ERROR: scanned 0 files in {target_dir}", file=sys.stderr)
        sys.exit(2)
    if found_hits:
        print(
            f"S004 FAILED ({len(found_hits)} hit(s) in {target_dir}): "
            + ", ".join(found_hits),
            file=sys.stderr,
        )
        sys.exit(1)
    print(f"S004 CLEAN: scanned {n_scanned} files in {target_dir} against {len(guard_hashes)} hashes")
    sys.exit(0)
