"""Descent hygiene: no private operator, client, project, or personal identifier
ships anywhere inside the repository — code, comments, templates, docs, or tests.

Forbidden tokens are stored as SHA-256 digests in packaging/forbidden_strings.txt
so the repository never carries private names or account IDs in plaintext (even
inside its own test suite, which worker drones read).
"""
import ast
import hashlib
import io
import re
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


def test_entire_repo_clean_of_forbidden_tokens():
    """Every tracked text file in the repo (including docs, specs, packaging,
    scripts, and tests) must be free of forbidden private/client/infra tokens."""
    hashes = _forbidden_hashes()
    hits = []
    skip_dirs = {".git", "__pycache__", ".pytest_cache", "dist", "build", ".venv", "venv", "debug"}
    for p in sorted(ROOT.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(ROOT)
        if any(part in skip_dirs for part in rel.parts):
            continue
        if p.suffix in (".png", ".ico", ".woff2", ".ttf", ".pyc", ".enc", ".zip", ".tar", ".gz"):
            continue
        try:
            txt = p.read_text(encoding="utf-8")
        except Exception:
            continue
        hit = _has_forbidden(txt, hashes)
        if hit:
            hits.append(f"{rel} ({hit})")
    assert not hits, "private token in repo files: " + ", ".join(hits)
