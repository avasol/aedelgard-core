#!/usr/bin/env python3
"""Clean-root public export for this repository.

Builds a publishable copy of the repository in ``--dest``:

* copies only tracked files (``git ls-files``) — or, for a plain directory,
  the files on disk — so untracked junk never reaches the public root;
* drops the internal runbooks, signing material, lineage notes and secret
  stores listed in :data:`DEFAULT_EXCLUDES` (plus VCS/cache directories and
  private key stores), the private digest guard set
  (``packaging/forbidden_strings.txt``) and every path marked ``export-ignore``
  in the source root's ``.gitattributes``;
* rewrites the LICENSE copyright holder to ``--copyright`` and
  ``github.com/<old-org>/`` links to ``--org``;
* audits the *exported* tree (after exclusions and rewrites) for forbidden
  private tokens (``packaging/forbidden_strings.txt`` digests plus every
  ``--blocklist-file`` rule), live-looking secrets, non-public email addresses
  and local operator paths;
* optionally initialises a fresh single-commit git repository on ``main``
  (``--init-git``), or commits the export on top of an existing clone of the
  public repository (``--onto-git``), so each release keeps the public history
  and opens as an ordinary pull request.  Both commits carry a
  ``Source-Commit: <sha>`` trailer naming the source commit.

Exit status: 0 = clean export, 1 = audit findings (or git failure),
2 = usage error (e.g. ``--dest`` inside ``--src``).

Usage (from the repo root)::

    python scripts/export_public.py --dest ../aedelgard-public --init-git \\
        --report-json ../export-report.json

Release onto the public repository's history (the normal path)::

    git clone https://github.com/avasol/aedelgard-core ../core
    git -C ../core checkout -b release/v<version> origin/main
    python scripts/export_public.py --dest ../core --onto-git \\
        --message "release: <version> (<title>)"
    git -C ../core push -u origin release/v<version>   # then open the PR

The audit is deliberately paranoid: a leak is a hard failure, never a warning.
Reports never echo the offending token itself — only its kind, path, line and
a truncated digest — so a report can be attached to a ticket safely.  The
privately-named tokens themselves live only as SHA-256 digests in
``packaging/forbidden_strings.txt``; this script reads that guard file and
never carries the plaintext.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import traceback
from dataclasses import dataclass
from pathlib import Path

try:  # keep unicode output sane on every platform
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):  # pragma: no cover - exotic streams
    pass

DEFAULT_SRC = Path(__file__).resolve().parent.parent
DEFAULT_ORG = "avasol"
DEFAULT_COPYRIGHT = "Millenion AB"

GIT_BRANCH = "main"
GIT_USER_NAME = "Aedelgard"
GIT_USER_EMAIL = "dev@aedelgard.com"
GIT_COMMIT_MESSAGE = "Initial public export"

#: Release-tooling digest guard set (ships in no artifact).  It is read from
#: ``--src`` to audit the export, but the file itself must never be exported:
#: unsalted digests of private names are guessable, so the list stays private.
FORBIDDEN_STRINGS_PATH = "packaging/forbidden_strings.txt"

#: ``gitattributes`` file consulted for ``export-ignore`` marked paths.
GITATTRIBUTES_NAME = ".gitattributes"

#: The gitattributes attribute whose presence drops a path from an export.
EXPORT_IGNORE_ATTRIBUTE = "export-ignore"

#: Internal runbooks, signing notes, lineage docs and operator units that must
#: never ship in a public export (repo-relative POSIX paths).
DEFAULT_EXCLUDES = (
    # Guard set: audited on the way in, never shipped on the way out.
    FORBIDDEN_STRINGS_PATH,
    "packaging/windows/CODE_SIGNING_EV.md",
    "packaging/windows/SIGNING.md",
    "packaging/windows/SIGNING_KEYS_OF_THE_KINGDOM.md",
    # Alternate spelling of the same runbook, so either name is dropped.
    "packaging/windows/SIGNING_KEYS_OF_THE_KING_DOM.md",
    "packaging/windows/MSIX_MIGRATION_SPEC.md",
    "docs/ROADMAP_macos_build.md",
    "docs/README_galadriel_lineage.md",
    "LINEAGE.md",
    "CACHING.md",
    "cmd/galadriel.service",
)

#: Directory names excluded anywhere in the tree.
EXCLUDED_DIR_NAMES = frozenset({".git", "__pycache__", ".pytest_cache"})

#: Exact file names excluded anywhere in the tree.
EXCLUDED_FILE_NAMES = frozenset({".env"})

#: File suffixes excluded anywhere in the tree (secret stores / key material).
EXCLUDED_SUFFIXES = (".enc", ".pfx", ".p12", ".pem", ".key")

# ── audit gates ──────────────────────────────────────────────────────────

#: Byte-for-byte copy of tests/test_no_private_names.py::_TOKEN_RE so the
#: digest gate keys on exactly the same tokens as the repository guard.
_TOKEN_RE = re.compile(r"/[a-z0-9._-]+/[a-z0-9._-]+|[a-z0-9]+(?:[._-][a-z0-9]+)+|[a-z0-9]+")

#: Email domains that are safe to publish.
ALLOWED_EMAIL_DOMAINS = frozenset(
    {
        "example.com",
        "example.org",
        "example.net",
        "aedelgard.com",
        "aedelgard.invalid",
        "aedelgard.local",
        "localhost",
        "anthropic.com",
        "github.com",
        "users.noreply.github.com",
    }
)

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")

#: Live-looking credentials. Matched line by line; a hit fails the export.
SECRET_PATTERNS = (
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("anthropic_key", re.compile(r"\bsk-ant-[0-9A-Za-z_\-]{8,}")),
    ("openai_key", re.compile(r"\bsk-[0-9A-Za-z_\-]{20,}")),
    ("github_token", re.compile(r"\bgh[pousr]_[0-9A-Za-z]{20,}")),
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    (
        "discord_webhook",
        re.compile(r"https://discord(?:app)?\.com/api/webhooks/\d+/[0-9A-Za-z_\-]+"),
    ),
    ("slack_webhook", re.compile(r"https://hooks\.slack\.com/services/[0-9A-Za-z/]+")),
)

#: Operator-only data mount. Assembled from two literals on purpose: the guard
#: set in packaging/forbidden_strings.txt treats the joined path as a private
#: identifier, so this exporter must not spell it out in one piece either.
_OPERATOR_MOUNT = "/mnt" "/ebs"

#: Canonical placeholder Windows user folders: docs and fixtures may show
#: ``C:\Users\alice\...``-style examples, so these names are never treated as
#: a local operator path.  Anything else in that position is a real username
#: and therefore a hard failure.  Matched case-insensitively.
PLACEHOLDER_WINDOWS_USERS = (
    "alice",
    "bob",
    "example",
    "redacted",
    "testuser",
    "user",
    "username",
    "you",
    "yourname",
)

#: Alternation of the placeholders plus the bracketed ``[redacted]`` spelling,
#: longest first so a prefix never shadows a longer name.
_WINDOWS_PLACEHOLDER_USERS = "(?:" + "|".join(
    [r"\[redacted\]"]
    + [re.escape(name) for name in sorted(PLACEHOLDER_WINDOWS_USERS, key=len, reverse=True)]
) + ")"

#: The user segment of a Windows profile path: a placeholder name followed by a
#: segment boundary (or end of line) means "not a real username".
_WINDOWS_USER_SEGMENT = (
    r"(?!" + _WINDOWS_PLACEHOLDER_USERS + r"(?:[\\/\s\"'<>]|$))[^\\/\s\"'<>]+"
)

#: Local operator paths that must never reach a published file.
LOCAL_PATH_PATTERNS = (
    re.compile(r"/home/ubuntu(?![\w.\-])"),
    re.compile(re.escape(_OPERATOR_MOUNT) + r"(?![\w.\-])"),
    re.compile(
        r"[A-Za-z]:[\\/]Users[\\/]" + _WINDOWS_USER_SEGMENT,
        re.IGNORECASE,
    ),
)

#: Paths allowed to name test fixtures / operator paths by their very nature.
SECRET_EXEMPT_PREFIXES = ("tests/", "harness/redact.py")
EMAIL_EXEMPT_PREFIXES = ("tests/",)
LOCAL_PATH_EXEMPT_PATHS = (
    "scripts/check_seed_clean.py",
    "scripts/export_public.py",
)

# ── rewrite rules ────────────────────────────────────────────────────────

_COPYRIGHT_RE = re.compile(
    r"(copyright\s+\(c\)\s+)(\d{4}(?:\s*[-\u2013]\s*\d{4})?)([ \t]+)([^\r\n]+)",
    re.IGNORECASE,
)
_LICENSE_NAME_RE = re.compile(r"^(?:licen[cs]e|copying)(?:\.[A-Za-z0-9]+)?$", re.IGNORECASE)


@dataclass(frozen=True)
class BlockRule:
    """A single ``--blocklist-file`` rule.

    ``text`` holds the literal (lowercased) or the digest; it is never echoed
    into a report for literal/digest rules, since it may be private.
    """

    index: int
    kind: str  # "literal" | "regex" | "sha256"
    text: str
    pattern: re.Pattern[str] | None = None


class Findings:
    """Ordered, de-duplicated audit findings (one entry per shipped offence)."""

    def __init__(self) -> None:
        self.items: list[dict[str, object]] = []
        self._seen: set[tuple[str, str, int, str]] = set()

    def add(self, kind: str, path: str, line: int, detail: str) -> None:
        key = (kind, path, line, detail)
        if key in self._seen:
            return
        self._seen.add(key)
        self.items.append({"kind": kind, "path": path, "line": line, "detail": detail})

    def __bool__(self) -> bool:
        return bool(self.items)

    def __len__(self) -> int:
        return len(self.items)


# ── helpers ──────────────────────────────────────────────────────────────


def _err(msg: str) -> None:
    print(f"export-public: {msg}", file=sys.stderr)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _tokens_in(text: str) -> set[str]:
    """Tokens plus separator-split parts of ``text``, lowercased (guard parity)."""
    low = text.lower()
    out: set[str] = set()
    for m in _TOKEN_RE.finditer(low):
        tok = m.group(0)
        out.add(tok)
        if any(sep in tok for sep in (".", "-", "_", "/")):
            for part in re.split(r"[.\-_/]+", tok):
                if part:
                    out.add(part)
    return out


def _decode_text(data: bytes) -> str | None:
    """Return decoded UTF-8 text, or ``None`` for binary payloads."""
    if b"\x00" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _read_text_file(path: Path) -> str | None:
    try:
        return _decode_text(path.read_bytes())
    except OSError:
        return None


def _is_excluded(
    rel: str, export_ignore: tuple[re.Pattern[str], ...] = ()
) -> bool:
    """True if the exported tree must not carry ``rel``."""
    parts = rel.split("/")
    if any(part in EXCLUDED_DIR_NAMES for part in parts[:-1]):
        return True
    name = parts[-1]
    if name in EXCLUDED_FILE_NAMES:
        return True
    if name.endswith(EXCLUDED_SUFFIXES):
        return True
    if rel in DEFAULT_EXCLUDES:
        return True
    # ``export-ignore`` paths (and the always-private guard set) never ship,
    # but the guard set is still read from the source for the leak audit.
    if _matches_export_ignore(rel, export_ignore):
        return True
    return False


def _is_license(rel: str) -> bool:
    return "/" not in rel and bool(_LICENSE_NAME_RE.match(rel))


def _under(rel: str, prefixes: tuple[str, ...]) -> bool:
    """True if ``rel`` is one of ``prefixes`` or lives below such a directory."""
    for prefix in prefixes:
        if rel == prefix:
            return True
        if prefix.endswith("/"):
            if rel.startswith(prefix):
                return True
        elif rel.startswith(prefix + "/"):
            return True
    return False


# ── gitattributes export-ignore ──────────────────────────────────────────


def _split_attr_line(line: str) -> list[str]:
    """Split a gitattributes line into tokens, honouring ``"double quotes"``."""
    tokens: list[str] = []
    buf: list[str] = []
    in_quotes = False
    escaped = False
    started = False
    for ch in line:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if ch == '"':
            in_quotes = not in_quotes
            started = True
            continue
        if ch.isspace() and not in_quotes:
            if started or buf:
                tokens.append("".join(buf))
                buf = []
                started = False
            continue
        buf.append(ch)
        started = True
    if escaped:  # trailing backslash: keep it literally
        buf.append("\\")
    if started or buf:
        tokens.append("".join(buf))
    return tokens


def _glob_to_regex(pattern: str) -> re.Pattern[str] | None:
    """Compile one gitattributes path glob into a regex (``None`` if unusable).

    Follows the gitignore/gitattributes wildmatch rules that matter here:
    ``*`` and ``?`` never cross a ``/``, ``**/`` spans any number of leading
    directories, ``[...]`` is a character class, and a pattern without a ``/``
    matches at any depth (basename match).
    """
    if not pattern:
        return None
    anchored = pattern.startswith("/")
    if anchored:
        pattern = pattern[1:]
    if not pattern:
        return None
    # A trailing slash names a directory; nothing below it is affected (git
    # does not recurse into matched directories for attributes), so match the
    # directory itself only.
    pattern = pattern.rstrip("/")
    if not pattern:
        return None

    out: list[str] = []
    i = 0
    length = len(pattern)
    while i < length:
        ch = pattern[i]
        if ch == "*":
            if pattern.startswith("**", i):
                if pattern.startswith("**/", i):
                    out.append("(?:[^/]+/)*")
                    i += 3
                    continue
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
            i += 1
            continue
        if ch == "?":
            out.append("[^/]")
            i += 1
            continue
        if ch == "[":
            j = i + 1
            if j < length and pattern[j] in "!^":
                j += 1
            if j < length and pattern[j] == "]":
                j += 1
            while j < length and pattern[j] != "]":
                j += 1
            if j >= length:  # unterminated class: treat '[' literally
                out.append(re.escape(ch))
                i += 1
                continue
            body = pattern[i + 1 : j]
            if body.startswith("!"):
                body = "^" + body[1:]
            out.append("[" + body + "]")
            i = j + 1
            continue
        if ch == "\\" and i + 1 < length:
            out.append(re.escape(pattern[i + 1]))
            i += 2
            continue
        out.append(re.escape(ch))
        i += 1

    body = "".join(out)
    if anchored or "/" in pattern:
        return re.compile("^" + body + "$")
    return re.compile("^(?:.*/)?" + body + "$")


def _attr_is_export_ignore(attrs: list[str]) -> bool:
    """True when the attributes of one line leave ``export-ignore`` set."""
    state = False
    for attr in attrs:
        if attr == EXPORT_IGNORE_ATTRIBUTE:
            state = True
        elif attr in ("-" + EXPORT_IGNORE_ATTRIBUTE, "!" + EXPORT_IGNORE_ATTRIBUTE):
            state = False
        elif attr.startswith(EXPORT_IGNORE_ATTRIBUTE + "="):
            # An explicit value (even a falsy one) still marks the attribute set.
            state = True
    return state


def _load_export_ignore(src: Path) -> tuple[re.Pattern[str], ...]:
    """Compile the ``export-ignore`` patterns from ``<src>/.gitattributes``.

    Missing or unreadable files simply yield no patterns; a malformed pattern
    is skipped rather than aborting the export.
    """
    text = _read_text_file(src / GITATTRIBUTES_NAME)
    if text is None:
        return ()
    patterns: list[re.Pattern[str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        tokens = _split_attr_line(line)
        if len(tokens) < 2:
            continue
        glob = tokens[0]
        if not glob or glob.startswith("!"):
            # Negative patterns are forbidden in gitattributes.
            continue
        if not _attr_is_export_ignore(tokens[1:]):
            continue
        compiled = _glob_to_regex(glob)
        if compiled is not None:
            patterns.append(compiled)
    return tuple(patterns)


def _matches_export_ignore(rel: str, patterns: tuple[re.Pattern[str], ...]) -> bool:
    """True if ``rel`` is marked ``export-ignore`` in ``src/.gitattributes``."""
    return any(pattern.match(rel) for pattern in patterns)


# ── source enumeration ───────────────────────────────────────────────────


def _git_toplevel(path: Path) -> Path | None:
    """Resolved work-tree root of ``path`` if git is available, else None."""
    if shutil.which("git") is None:
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    top = proc.stdout.strip()
    if not top:
        return None
    try:
        return Path(top).resolve()
    except OSError:  # pragma: no cover - defensive
        return None


def _git_ls_files(src: Path) -> list[str] | None:
    """Tracked files (repo-relative POSIX paths), or None if not usable."""
    toplevel = _git_toplevel(src)
    if toplevel is None or toplevel != src:
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(src), "ls-files", "-z"],
            capture_output=True,
            check=False,
            timeout=300,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    text = proc.stdout.decode("utf-8", errors="surrogateescape")
    return [entry for entry in text.split("\x00") if entry]


def _walk_files(src: Path) -> list[str]:
    """Every regular file below ``src`` (repo-relative POSIX paths)."""
    out: list[str] = []
    for path in sorted(src.rglob("*")):
        rel = path.relative_to(src).as_posix()
        parts = rel.split("/")
        if any(part in EXCLUDED_DIR_NAMES for part in parts[:-1]):
            continue
        if path.is_symlink() and not path.exists():
            continue
        if not path.is_file():
            continue
        out.append(rel)
    return out


def _source_files(src: Path) -> list[str]:
    """Tracked files when ``src`` is a git work tree, else the on-disk files."""
    listed = _git_ls_files(src)
    if listed is not None:
        return sorted(set(listed))
    return _walk_files(src)


def _detect_old_org(src: Path) -> str | None:
    """Owner segment of ``origin`` when it points at a github.com repository."""
    if _git_toplevel(src) is None:
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", str(src), "config", "--get", "remote.origin.url"],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    match = re.search(r"github\.com[:/]+([^/\s]+)/", proc.stdout.strip(), re.IGNORECASE)
    return match.group(1) if match else None


# ── copy + rewrite ───────────────────────────────────────────────────────


def _rewrite_text(
    rel: str, text: str, *, org: str, old_org: str | None, copyright_holder: str
) -> str:
    """Apply the public-identity rewrites to one text file."""
    if old_org and old_org.lower() != org.lower():
        text = re.sub(
            r"github\.com/" + re.escape(old_org) + r"/",
            f"github.com/{org}/",
            text,
            flags=re.IGNORECASE,
        )
    if _is_license(rel):
        text = _COPYRIGHT_RE.sub(
            lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{copyright_holder}",
            text,
        )
    return text


def _copy_tree(
    src: Path,
    dest: Path,
    files: list[str],
    *,
    org: str,
    old_org: str | None,
    copyright_holder: str,
    excluded: list[str],
    export_ignore: tuple[re.Pattern[str], ...] = (),
) -> int:
    """Populate the already-created ``dest``; returns the number of kept files."""
    kept = 0
    for rel in files:
        if _is_excluded(rel, export_ignore):
            excluded.append(rel)
            continue
        src_path = src / rel
        if not src_path.is_file():
            continue
        dst_path = dest / rel
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        data = src_path.read_bytes()
        text = _decode_text(data)
        if text is None:
            dst_path.write_bytes(data)
        else:
            rewritten = _rewrite_text(
                rel, text, org=org, old_org=old_org, copyright_holder=copyright_holder
            )
            dst_path.write_bytes(rewritten.encode("utf-8"))
        # Keep the mode bits: a shipped hook or build script must stay executable.
        shutil.copymode(src_path, dst_path)
        kept += 1
    return kept


# ── blocklist parsing ────────────────────────────────────────────────────


def _load_forbidden_hashes(src: Path) -> set[str]:
    """SHA-256 digests from the repository guard set (empty if absent)."""
    path = src / FORBIDDEN_STRINGS_PATH
    hashes: set[str] = set()
    if not path.is_file():
        return hashes
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return hashes
    for line in text.splitlines():
        line = line.strip().lower()
        if line.startswith("sha256:") and len(line) == 71:
            hashes.add(line[7:])
    return hashes


def _parse_blocklist(path: Path, start_index: int = 1) -> list[BlockRule]:
    """Parse a blocklist file: ``sha256:<hex>``, ``re:<regex>`` or plain text."""
    text = path.read_text(encoding="utf-8")
    rules: list[BlockRule] = []
    index = start_index
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        lowered = line.lower()
        if lowered.startswith("sha256:"):
            digest = lowered[7:].strip()
            if len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
                rules.append(BlockRule(index, "sha256", digest))
            else:
                _err(f"ignoring malformed sha256 rule in {path}")
        elif lowered.startswith("re:"):
            pattern = line[3:]
            try:
                rules.append(
                    BlockRule(index, "regex", pattern, re.compile(pattern, re.IGNORECASE))
                )
            except re.error as exc:
                _err(f"ignoring invalid regex rule in {path}: {exc}")
        else:
            rules.append(BlockRule(index, "literal", lowered))
        index += 1
    return rules


# ── audit ────────────────────────────────────────────────────────────────


def _audit(
    dest: Path,
    *,
    rules: list[BlockRule],
    forbidden_hashes: set[str],
    findings: Findings,
) -> None:
    """Audit the exported tree. Every gate reads the bytes that would ship."""
    for path in sorted(dest.rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        rel = path.relative_to(dest).as_posix()
        if rel.split("/", 1)[0] == ".git":  # --onto-git keeps the clone's history
            continue
        text = _read_text_file(path)
        if text is None:  # binary payload: nothing textual to leak
            continue
        scan_secrets = not _under(rel, SECRET_EXEMPT_PREFIXES)
        scan_email = not _under(rel, EMAIL_EXEMPT_PREFIXES)
        scan_paths = not _under(rel, LOCAL_PATH_EXEMPT_PATHS)
        # The guard list itself holds nothing but digests: never self-flag it.
        scan_digests = rel != FORBIDDEN_STRINGS_PATH

        for lineno, line in enumerate(text.splitlines(), start=1):
            # (1) forbidden private tokens: repo digest guard + blocklist rules
            if scan_digests:
                _check_digests(rel, line, lineno, forbidden_hashes, findings)
            if rules:
                _check_blocklist_rules(rel, line, lineno, rules, findings)

            # (2) live-looking secrets
            if scan_secrets:
                for kind, pattern in SECRET_PATTERNS:
                    if pattern.search(line):
                        findings.add("secret", rel, lineno, f"live-looking {kind} credential")
                        break

            # (3) non-public email addresses
            if scan_email:
                for match in _EMAIL_RE.finditer(line):
                    domain = match.group(0).rsplit("@", 1)[-1].lower().strip(".")
                    if domain not in ALLOWED_EMAIL_DOMAINS:
                        findings.add("email", rel, lineno, "non-public email domain (redacted)")
                        break

            # (4) local operator paths
            if scan_paths:
                for pattern in LOCAL_PATH_PATTERNS:
                    if pattern.search(line):
                        findings.add(
                            "local_path", rel, lineno, "local operator path in published file"
                        )
                        break


def _check_digests(
    rel: str,
    line: str,
    lineno: int,
    forbidden_hashes: set[str],
    findings: Findings,
) -> None:
    if not forbidden_hashes:
        return
    for token in _tokens_in(line):
        digest = _sha256(token)
        if digest in forbidden_hashes:
            findings.add(
                "forbidden_string", rel, lineno, f"forbidden token sha256:{digest[:12]}"
            )


def _check_blocklist_rules(
    rel: str, line: str, lineno: int, rules: list[BlockRule], findings: Findings
) -> None:
    low = line.lower()
    for rule in rules:
        if rule.kind == "literal":
            if rule.text and rule.text in low:
                findings.add("blocklist", rel, lineno, f"blocklist rule #{rule.index} (literal)")
        elif rule.kind == "regex":
            if rule.pattern is not None and rule.pattern.search(line):
                findings.add("blocklist", rel, lineno, f"blocklist rule #{rule.index} (regex)")
        else:  # sha256 digest of a token
            for token in _tokens_in(line):
                if _sha256(token) == rule.text:
                    findings.add(
                        "blocklist",
                        rel,
                        lineno,
                        f"blocklist rule #{rule.index} (sha256:{rule.text[:12]})",
                    )
                    break


# ── git ──────────────────────────────────────────────────────────────────


def _git_env() -> dict[str, str]:
    """Environment with the public export identity baked in."""
    env = os.environ.copy()
    env.update(
        {
            "GIT_AUTHOR_NAME": GIT_USER_NAME,
            "GIT_AUTHOR_EMAIL": GIT_USER_EMAIL,
            "GIT_COMMITTER_NAME": GIT_USER_NAME,
            "GIT_COMMITTER_EMAIL": GIT_USER_EMAIL,
            "GIT_TERMINAL_PROMPT": "0",
        }
    )
    return env


def _git(dest: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(dest), *args],
        capture_output=True,
        text=True,
        check=False,
        env=_git_env(),
        timeout=600,
    )


def _source_commit(src: Path) -> str | None:
    """Full SHA of ``src``'s checked-out commit, or None outside git."""
    if _git_toplevel(src) is None:
        return None
    proc = _git(src, "rev-parse", "--verify", "HEAD")
    sha = proc.stdout.strip()
    return sha if proc.returncode == 0 and sha else None


def _commit_message(subject: str, source_sha: str | None) -> str:
    if not source_sha:
        return subject
    return f"{subject.rstrip()}\n\nSource-Commit: {source_sha}\n"


def _commit(dest: Path, message: str) -> tuple[bool, str | None]:
    """Stage the whole tree in ``dest`` and commit it as the export identity."""
    add = _git(dest, "add", "-A")
    if add.returncode != 0:
        return False, (add.stderr or add.stdout).strip()
    commit = _git(
        dest,
        "-c",
        "commit.gpgsign=false",
        "-c",
        f"user.name={GIT_USER_NAME}",
        "-c",
        f"user.email={GIT_USER_EMAIL}",
        "commit",
        "-q",
        "--no-gpg-sign",
        "--no-verify",
        "-m",
        message,
    )
    if commit.returncode != 0:
        return False, (commit.stderr or commit.stdout).strip() or "nothing to commit"
    return True, None


def _onto_git_head(dest: Path) -> str | None:
    """Error text unless ``dest`` is the root of a clone with a checked-out commit."""
    if not (dest / ".git").exists():
        return f"--onto-git needs --dest to be a git clone of the public repo: {dest}"
    if _git_toplevel(dest) != dest:
        return f"--onto-git needs --dest to be the clone's top-level directory: {dest}"
    if _git(dest, "rev-parse", "--verify", "HEAD").returncode != 0:
        return f"--onto-git needs a checked-out commit in {dest} to build on"
    return None


def _init_git(dest: Path, message: str) -> tuple[bool, str | None]:
    """Create a fresh single-commit repository on ``main``: (ok, error)."""
    if shutil.which("git") is None:
        return False, "git executable not found"
    try:
        proc = subprocess.run(
            ["git", "init", "-q", f"--initial-branch={GIT_BRANCH}", str(dest)],
            capture_output=True,
            text=True,
            check=False,
            env=_git_env(),
            timeout=120,
        )
        if proc.returncode != 0:
            # Older git without --initial-branch: init, then point HEAD at main.
            proc = subprocess.run(
                ["git", "init", "-q", str(dest)],
                capture_output=True,
                text=True,
                check=False,
                env=_git_env(),
                timeout=120,
            )
            if proc.returncode != 0:
                return False, (proc.stderr or proc.stdout).strip()
            _git(dest, "symbolic-ref", "HEAD", f"refs/heads/{GIT_BRANCH}")

        # Local identity so the commit works with no global git config at all.
        _git(dest, "config", "user.name", GIT_USER_NAME)
        _git(dest, "config", "user.email", GIT_USER_EMAIL)
        _git(dest, "config", "commit.gpgsign", "false")
        _git(dest, "checkout", "-q", "-B", GIT_BRANCH)
        return _commit(dest, message)
    except (OSError, subprocess.SubprocessError) as exc:  # pragma: no cover
        return False, str(exc)


# ── report ───────────────────────────────────────────────────────────────


def _write_report(path: Path, report: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="export_public.py",
        description="Export a clean public root of this repository and audit it.",
    )
    parser.add_argument("--src", default=str(DEFAULT_SRC), help="source tree (default: repo root)")
    parser.add_argument("--dest", required=True, help="destination directory (recreated)")
    parser.add_argument("--org", default=DEFAULT_ORG, help="public GitHub org/user name")
    parser.add_argument(
        "--old-org",
        default=None,
        help="private org to rewrite away (default: autodetected from origin)",
    )
    parser.add_argument("--copyright", default=DEFAULT_COPYRIGHT, help="LICENSE copyright holder")
    parser.add_argument(
        "--blocklist-file",
        action="append",
        default=[],
        metavar="PATH",
        help="extra blocklist rules (sha256:<hex>, re:<regex>, or plain substring)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--init-git", action="store_true", help="create a single-commit git repo")
    mode.add_argument(
        "--onto-git",
        action="store_true",
        help="--dest is a clone of the public repo: keep its history, replace the "
        "tree and commit the export on top of the checked-out commit",
    )
    parser.add_argument(
        "--message",
        default=None,
        help=f"commit subject/body for --init-git/--onto-git (default: {GIT_COMMIT_MESSAGE!r} "
        "for --init-git, 'release: export of <source sha>' for --onto-git)",
    )
    parser.add_argument("--report-json", default=None, metavar="PATH", help="write a JSON report")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    try:
        src = Path(args.src).expanduser().resolve()
        dest_arg = Path(args.dest).expanduser()
        dest = dest_arg.resolve()
    except OSError as exc:  # pragma: no cover - exotic paths
        _err(f"cannot resolve paths: {exc}")
        return 2

    if not src.is_dir():
        _err(f"--src is not a directory: {src}")
        return 2
    if dest_arg.is_symlink():
        # Recreating the tree would delete whatever the link points at.
        _err(f"--dest must be a real directory, not a symlink: {dest_arg}")
        return 2
    if dest.parent == dest:
        _err("--dest must not be a filesystem root")
        return 2
    if dest == src or dest.is_relative_to(src):
        _err(f"--dest must live outside --src ({dest} is inside {src})")
        return 2
    if src.is_relative_to(dest):
        _err(f"--src must not live inside --dest ({src} is inside {dest})")
        return 2

    org: str = args.org
    old_org: str | None = args.old_org or _detect_old_org(src)
    copyright_holder: str = args.copyright

    report_path = Path(args.report_json).expanduser().resolve() if args.report_json else None
    if report_path is not None:
        # A report inside the source would pollute the repo; one inside the
        # destination would ship with the export (and be committed by --init-git).
        if report_path.is_relative_to(src):
            _err(f"--report-json must not be written inside --src: {report_path}")
            return 2
        if report_path.is_relative_to(dest):
            _err(f"--report-json must not be written inside --dest: {report_path}")
            return 2

    # Validate the extra guard rules up front: a typo'd path must not silently
    # disable a gate halfway through an export.
    rules: list[BlockRule] = []
    for raw in args.blocklist_file:
        blocklist = Path(raw).expanduser()
        if not blocklist.is_file():
            _err(f"--blocklist-file not found: {blocklist}")
            return 2
        try:
            rules.extend(_parse_blocklist(blocklist, start_index=len(rules) + 1))
        except (OSError, UnicodeDecodeError) as exc:
            _err(f"cannot read --blocklist-file {blocklist}: {exc}")
            return 2
    forbidden_hashes = _load_forbidden_hashes(src)
    # Read the attribute rules from the source root: ``export-ignore`` paths are
    # never copied, but the guard set above is still audited against the export.
    export_ignore = _load_export_ignore(src)

    files = _source_files(src)
    source_sha = _source_commit(src)

    if args.onto_git:
        problem = _onto_git_head(dest) if dest.is_dir() else f"--dest not found: {dest}"
        if problem:
            _err(problem)
            return 2

    # Clean root: recreate the destination before copying (--onto-git keeps .git).
    try:
        if args.onto_git:
            for child in dest.iterdir():
                if child.name == ".git":
                    continue
                if child.is_dir() and not child.is_symlink():
                    shutil.rmtree(child)
                else:
                    child.unlink()
        elif dest.exists() and not dest.is_dir():
            dest.unlink()
        elif dest.exists():
            shutil.rmtree(dest)
        dest.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        _err(f"cannot prepare --dest {dest}: {exc}")
        return 1

    excluded: list[str] = []
    try:
        file_count = _copy_tree(
            src,
            dest,
            files,
            org=org,
            old_org=old_org,
            copyright_holder=copyright_holder,
            excluded=excluded,
            export_ignore=export_ignore,
        )
    except OSError as exc:
        _err(f"copy failed: {exc}")
        return 1

    findings = Findings()
    _audit(dest, rules=rules, forbidden_hashes=forbidden_hashes, findings=findings)

    git_initialized = False
    git_committed = False
    if args.init_git or args.onto_git:
        if findings:
            # Never seal a dirty tree into a commit; the caller must fix it first.
            _err("skipping git commit: the exported tree is not clean")
        elif args.init_git:
            message = _commit_message(args.message or GIT_COMMIT_MESSAGE, source_sha)
            ok, error = _init_git(dest, message)
            if ok:
                git_initialized = True
            else:
                _err(f"git init failed: {error}")
                findings.add("git", ".git", 0, "git initialization failed")
        else:
            default = f"release: export of {source_sha or 'source tree'}"
            ok, error = _commit(dest, _commit_message(args.message or default, source_sha))
            if ok:
                git_committed = True
            else:
                _err(f"git commit failed: {error}")
                findings.add("git", ".git", 0, "git commit onto the public history failed")

    report: dict[str, object] = {
        "ok": not findings,
        "file_count": file_count,
        "excluded_count": len(excluded),
        "excluded_files": sorted(excluded),
        "findings": findings.items,
        "git_initialized": git_initialized,
        "git_committed_onto": git_committed,
        "source_commit": source_sha,
        "org": org,
        "copyright": copyright_holder,
        "old_org": old_org,
    }
    if report_path is not None:
        try:
            _write_report(report_path, report)
        except OSError as exc:
            _err(f"cannot write report {report_path}: {exc}")
            return 1

    if findings:
        print(
            f"export-public: NOT CLEAN — {len(findings)} finding(s) in {dest}",
            file=sys.stderr,
        )
        for item in findings.items:
            print(
                f"  x {item['kind']}: {item['path']}:{item['line']} — {item['detail']}",
                file=sys.stderr,
            )
        print(
            "export-public: fix the source or extend the exclusions; do NOT publish this tree.",
            file=sys.stderr,
        )
        return 1

    print(
        f"export-public: clean export -> {dest} "
        f"({file_count} files, {len(excluded)} excluded"
        + (", git initialised" if git_initialized else "")
        + (", committed onto existing history" if git_committed else "")
        + ")"
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:  # pragma: no cover
        _err("interrupted")
        sys.exit(130)
    except Exception:  # pragma: no cover - never crash without a message
        traceback.print_exc()
        sys.exit(1)
