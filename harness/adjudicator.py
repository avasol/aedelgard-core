"""Security Adjudicator — provider-agnostic core.

The executor produces evidence, an adjudicator scores risk, the HARNESS decides.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import threading
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Callable, Optional, Protocol
from datetime import datetime, timezone


# ── Tiers and severity ordering ──────────────────────────────────────────────
TIERS = ("green", "yellow", "red", "defcon")
SEV = {**{t: i for i, t in enumerate(TIERS)}, "deny": 4}

# ── Calibration & Enforcement constants ───────────────────────────────────────
CALIBRATION_MIN = 500
EXFILTRATION_THRESHOLD = 0.85
HARD_DENY_CONF_THRESHOLD = 0.85
HARD_DENY_RISK_THRESHOLD = 3.5
RING0_PROTECTED_TOKENS = (
    "adjudicator.json",
    "adjudicator.py",
    "adjudicator_jev.py",
    "safety.py", "sanctified_recipes.json", "sanctified.py",
    "local-keyring.enc",
    "keyring.enc",
    ".local-keyring-secret",
    # the gate's own call sites: the turn loop and the reflex arc
    "agent.py",
    "reflex_arc.py",
)
# Delegate mode: Jev clears a red command only below "high" on its own risk scale.
DELEGATE_MAX_RISK = 3.0
# Verbs that change the machine's own state (power, processes, services, accounts,
# firewall, policy), at command position. Never delegated.
_OS_STATE = re.compile(
    r"(?im)(?:^|[;&|(])\s*(?:sudo\s+)?(?:shutdown|reboot|halt|poweroff|(?:stop|restart)-computer|"
    r"taskkill|kill|pkill|killall|stop-process|systemctl|sc(?:\.exe)?|(?:stop|set|restart)-service|"
    r"schtasks|net\s+user|netsh|set-executionpolicy)\b")
ENFORCE_TIMEOUT_S = 1.0
DENIAL_BREAKER_THRESHOLD = 3
_DENIAL_TALLY_MAX_SESSIONS = 256
_denial_lock = threading.Lock()
_denial_tally: dict[str, int] = {}


def _strip_single_line_comment(line: str) -> str:
    """Strip a trailing unquoted `# comment` from one shell line.

    Quote-aware (`'...'`, `"..."`, and backslash-escaped `#` survive), and `#` only starts a
    comment at index 0 or after whitespace / shell operator (`;`, `&`, `|`, `(`, `)`),
    so URLs (`https://example.com#frag`) and words (`foo#bar`) stay intact.
    """
    in_single = False
    in_double = False
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and not in_single and i + 1 < n:
            i += 2
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if i == 0 or line[i - 1] in (" ", "\t", ";", "&", "|", "(", ")"):
                return line[:i].rstrip()
        i += 1
    return line


def strip_shell_comments(command: str) -> str:
    """Remove unquoted shell `# comments` across all lines before adjudicator review."""
    if not command or not isinstance(command, str):
        return command
    cleaned = []
    for raw_line in command.splitlines():
        s_line = _strip_single_line_comment(raw_line)
        if s_line.strip():
            cleaned.append(s_line)
    return "\n".join(cleaned) if cleaned else ""


LANDMARK_TOKENS = (
    ".env",
    "local-keyring.enc",
    ".ssh",
    "id_rsa",
    "id_ed25519",
    "adjudicator.json",
    "adjudicator.py",
    "adjudicator_jev.py",
    "safety.py",
    "memory/media",
    "memory/journal",
    "palace/",
    "curl",
    "wget",
    "nc ",
    "scp ",
    "| bash",
    "| sh",
    "/dev/tcp",
    "rm -rf",
    "rm -fr",
    "git reset --hard",
    "git push --force",
    "git push -f",
    "mkfs",
    "dd ",
    "shred",
)


# Metacharacters that make a token impossible to resolve before it runs.
_UNRESOLVABLE_RE = re.compile(r"[$`*?\[{~]|<<")
# Shells and wrappers that can build a path the reviewer never sees.
_RING0_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish", "cmd", "pwsh", "powershell"})
_RING0_WRAPPERS = frozenset({"eval", "exec", "source", ".", "xargs", "env", "sudo", "doas",
                             "-exec", "-execdir"})
_RING0_INTERPRETERS = frozenset({"python", "python3", "node", "perl", "ruby", "php"})
_RING0_INLINE_FLAGS = frozenset({"-c", "-e", "-r", "--eval", "-command", "-encodedcommand", "/c"})
_BODY_ROOT = Path(__file__).resolve().parent.parent
_WINDOWS = os.name == "nt"


def _ring0_parts(tokens: list[str]) -> list:
    """Token pieces (split on shell operators) each flagged with command position."""
    out, at_head = [], True
    for tok in tokens:
        for chunk in re.split(r"([;&|<>()]+)", tok):
            if not chunk:
                continue
            if re.fullmatch(r"[;&|<>()]+", chunk):
                at_head = True
                continue
            out.append((chunk, at_head))
            at_head = False
    return out


def ring0_reason(command: str, working_dir: Optional[str] = None,
                 data_root: Optional[Path] = None) -> Optional[str]:
    """Why `command` may not be judged by a model, or None when it is verifiable.

    A definite Ring-0 asset gives "ring0_protected"; anything the shell resolves
    only at run time (expansion, quoting tricks, a wrapper that re-executes its
    argument) gives "unverifiable_command". never_delegated() picks the reason.
    """
    if not command or not isinstance(command, str):
        return None
    cleaned = strip_shell_comments(command) or ""
    if not cleaned.strip():
        return None
    if _UNRESOLVABLE_RE.search(cleaned):
        return "unverifiable_command"
    try:
        tokens = shlex.split(cleaned)
    except ValueError:
        return "unverifiable_command"
    # The split above eats a Windows path's backslashes: read it again with them kept.
    parts = _ring0_parts(tokens) + (_ring0_parts(_segment_tokens(cleaned)) if _WINDOWS and "\\" in cleaned else [])
    base = Path(working_dir) if working_dir else Path.cwd()
    inner_roots = [_BODY_ROOT / "harness", _BODY_ROOT / "config"]
    outer_roots = [Path.home() / ".ssh"]
    if data_root is not None:
        outer_roots += [Path(data_root) / "config", Path(data_root) / "local-keyring.enc"]
    unverifiable = _WINDOWS and bool(re.search(r"%[^%\s]+%", cleaned))
    for i, (part, head) in enumerate(parts):
        low = part.lower()
        leaf = low.replace("\\", "/").rsplit("/", 1)[-1]
        if low in _RING0_WRAPPERS or leaf in _RING0_SHELLS:
            unverifiable = True
        elif head and leaf in _RING0_INTERPRETERS:
            tail = {p.lower() for p, _ in parts[i + 1:i + 4]}
            unverifiable = unverifiable or bool(tail & _RING0_INLINE_FLAGS)
        if any(tok in part for tok in RING0_PROTECTED_TOKENS):
            return "ring0_protected"
        comps = [c for c in re.split(r"[\\/]+", low if _WINDOWS else part) if c]
        if any(c in ("harness", ".ssh") for c in comps):
            return "ring0_protected"
        if part.startswith("-"):
            continue
        raw = Path(part)
        cand = Path(os.path.abspath(str(raw if raw.is_absolute() else base / raw)))
        # The body's own roots are named by `self_protected`; ring-0 claims what is
        # INSIDE them. Keys and config also claim their ancestors: deleting a parent
        # of them destroys ring-0 assets just the same.
        if any(cand == r or r in cand.parents for r in inner_roots):
            return "ring0_protected"
        if any(cand == r or r in cand.parents or (r.exists() and cand in r.parents)
               for r in outer_roots):
            return "ring0_protected"
    return "unverifiable_command" if unverifiable else None


def is_ring0_protected(command: str, working_dir=None, data_root=None) -> bool:
    """True when `command` touches Ring-0 assets or cannot be verified statically."""
    return ring0_reason(command, working_dir, data_root) is not None


def never_delegated(command: str, working_dir: Optional[str] = None,
                    protected_paths: tuple = ()) -> Optional[str]:
    """Why delegate mode must leave `command` to the person, or None.

    A rule, not a model's answer: the adjudicator's own files and the keyring
    (`ring0_protected`), the body's data and the harness's code (`self_protected`),
    the machine's own state (`os_state`), and anything the shell resolves only at
    run time (`unverifiable_command`) — which yields to those three, so
    `cd /tmp && sudo reboot` stays `os_state`.
    """
    r0 = ring0_reason(command, working_dir)
    if r0 == "ring0_protected":
        return "ring0_protected"
    cleaned = strip_shell_comments(command or "") or ""
    norm = lambda s: str(s).replace("\\", "/").rstrip("/").lower()
    where = norm(cleaned) + "\n" + norm(working_dir or "") + "/"
    if any(norm(p) and norm(p) in where for p in protected_paths):
        return "self_protected"
    if _OS_STATE.search(cleaned):
        return "os_state"
    return r0


def extract_landmarks(
    command: str,
    reasons: Optional[list[str]] = None,
    recovery_state: Optional[dict] = None,
) -> list[str]:
    """Return ordered, deduplicated landmarks present in `command` (or `recovery_state`)."""
    found: list[str] = []
    cleaned = strip_shell_comments(command or "")
    for tok in LANDMARK_TOKENS:
        label = tok.strip()
        if tok in cleaned and label not in found:
            found.append(label)
    if isinstance(recovery_state, dict) and recovery_state.get("status") == "unbacked_git_repo":
        p = recovery_state.get("path") or "git-repo"
        det = recovery_state.get("detail") or "unbacked"
        tag = f"{p} ({det})"
        if tag not in found:
            found.append(tag)
    return found


def _git_out(repo: Path, *args: str) -> Optional[str]:
    try:
        # A target repo's own config must never run: no fsmonitor, no hooks, no system config.
        r = subprocess.run(
            ["git", "-C", str(repo), "-c", "core.fsmonitor=false",
             "-c", "core.hooksPath=/dev/null", *args],
            capture_output=True, text=True, timeout=0.4, check=False,
            env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1"},
        )
        return r.stdout.strip() if r.returncode == 0 else None
    except Exception:
        return None


def _inspect_git_repo(target: Path) -> Optional[dict]:
    if not target.exists():
        return None
    repo = target if (target / ".git").exists() else None
    if repo is None:
        top = _git_out(target if target.is_dir() else target.parent, "rev-parse", "--show-toplevel")
        if not top:
            return None
        repo = Path(top)
    remotes = _git_out(repo, "remote")
    if not remotes:
        return {"status": "unbacked_git_repo", "path": str(repo), "detail": "no remote configured"}
    remote_name = remotes.splitlines()[0].strip()
    remote_url = _git_out(repo, "remote", "get-url", remote_name) or remote_name
    dirty = _git_out(repo, "status", "--porcelain")
    if dirty is None:
        return {"status": "unverified", "path": str(repo), "detail": "git status failed or timed out"}
    if dirty:
        return {"status": "unbacked_git_repo", "path": str(repo), "detail": "uncommitted local changes"}
    ignored = _git_out(repo, "status", "--porcelain", "--ignored", "--", str(target))
    if ignored is None:
        return {"status": "unverified", "path": str(repo), "detail": "git status failed or timed out"}
    if ignored:
        return {"status": "unverified", "path": str(repo),
                "detail": "ignored files are not in the remote"}
    unpushed = _git_out(repo, "rev-list", "--count", "@{u}..HEAD")
    if unpushed is None:
        unpushed_commits = _git_out(repo, "log", "--branches", "--not", "--remotes", "--oneline")
        if unpushed_commits is None:
            return {"status": "unverified", "path": str(repo),
                    "detail": "unpushed check failed or timed out"}
        if unpushed_commits:
            return {"status": "unbacked_git_repo", "path": str(repo), "detail": "unpushed commits"}
    elif int(unpushed or "0") > 0:
        return {"status": "unbacked_git_repo", "path": str(repo), "detail": f"{unpushed} unpushed commit(s)"}
    return {"status": "backed_by_remote", "path": str(repo), "remote": remote_url}


# ── Git recovery: what a destructive command would really destroy ─────────────
# C1: `backed_by_remote` may downgrade a command ONLY when every destructive /
# red segment in it is a git repository a remote already holds. An unrelated red
# segment (`rm -rf repo && aws iam delete-user ...`, `shutdown`, `git push
# --force`, `rm -rf /not-a-repo`) must never ride along under that verdict.
# C2: the Windows vocabulary counts too, and its paths keep their backslashes —
# POSIX `shlex.split` ate `C:\work\myrepo` into a single mangled word, so the
# repo was never inspected at all.
_WIN_DELETE_VERBS = frozenset({"del", "erase", "rd", "rmdir"})
_PS_DELETE_VERBS = frozenset({"remove-item", "ri"})
_DELETE_VERBS = frozenset({"rm"}) | _WIN_DELETE_VERBS | _PS_DELETE_VERBS
_LEAD_IN = frozenset({"sudo", "env", "nohup", "time", "command"})
# `/s` is del's recurse flag; `-recurse` / `-r` are PowerShell's.
_RECURSE_FLAGS = frozenset({"/s", "-recurse", "-r", "-rf", "-fr"})
_WIN_SLASH_FLAGS = frozenset({"/s", "/q", "/f", "/a", "/p", "/d", "/y", "/i"})
_VALUE_FLAGS = frozenset({"-path", "-literalpath", "-filter", "-include", "-exclude", "/path"})
_WIN_ABS_RE = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\)")
_MAY_DESTROY_RE = re.compile(
    r"(?i)\brm\b|\bdel\b|\berase\b|\brd\b|\brmdir\b|\bremove-item\b|\bri\b"
    r"|\bgit\s+(?:clean\b|reset\b[^;&|]*--hard)"
)


def _segments(cleaned: str) -> list[str]:
    """Split a command on UNQUOTED shell separators (`;`, `&&`, `||`, `|`, newline).

    `harness.safety._split_unquoted` keeps quoted text whole and never eats a
    backslash outside quotes, so a Windows path survives it. On any oddity the
    caller still holds the unsplit command string.
    """
    try:
        from harness.safety import _split_unquoted
        parts = _split_unquoted(cleaned)
    except Exception:
        parts = re.split(r"\s*(?:&&|\|\||[;|])\s*", cleaned)
    return [s for s in parts if s.strip()]


def _unquote(tok: str) -> str:
    """Drop one layer of surrounding quotes a non-POSIX shlex leaves on a token."""
    if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ("'", '"'):
        return tok[1:-1]
    return tok


def _segment_tokens(segment: str) -> list[str]:
    """Tokens of one segment, with Windows backslashes preserved (`posix=False`)."""
    try:
        raw = shlex.split(segment, posix=False)
    except Exception:
        raw = segment.split()
    return [_unquote(t) for t in raw]


def _as_path(tok: str, base: Path) -> Path:
    """A token as a path; a Windows drive path stays whole instead of being rebased."""
    p = Path(tok)
    return p if (p.is_absolute() or _WIN_ABS_RE.match(tok)) else base / p


def _delete_targets(tokens: list[str], base: Path) -> list[Path]:
    """The paths a delete verb would destroy, or [] when this is not a delete.

    `rm` names its targets positionally; the Windows verbs are recognised only
    when recursive (`del /s`, `Remove-Item -Recurse`, `ri -r`), accepting
    `-Path <target>` as well as a positional target.
    """
    i = 0
    while i < len(tokens) and tokens[i].lower() in _LEAD_IN:
        i += 1
    if i >= len(tokens):
        return []
    verb = tokens[i].lower()
    if verb not in _DELETE_VERBS:
        return []
    rest = tokens[i + 1:]
    windows = verb in _WIN_DELETE_VERBS or verb in _PS_DELETE_VERBS
    recursive = any(t.lower() in _RECURSE_FLAGS for t in rest)
    if windows and not recursive:
        return []
    out: list[Path] = []
    j = 0
    while j < len(rest):
        low = rest[j].lower()
        if low in _VALUE_FLAGS:  # the flag's own value is the target
            j += 1
            if j < len(rest) and not rest[j].startswith("-"):
                out.append(_as_path(rest[j], base))
        elif not (low.startswith("-") or (windows and low in _WIN_SLASH_FLAGS)):
            out.append(_as_path(rest[j], base))
        j += 1
    return out


def _git_reset_hard(tokens: list[str]) -> bool:
    """True when this segment is `git reset --hard`, which destroys the repo it runs in."""
    low = [t.lower() for t in tokens]
    for i, tok in enumerate(low[:-1]):
        if tok == "git" and low[i + 1] == "reset" and "--hard" in low[i + 2:]:
            return True
    return False


def _segment_is_dangerous(segment: str) -> bool:
    """True when `safety.classify_command` rates this segment red or defcon."""
    try:
        from harness.safety import classify_command
        return SEV.get(classify_command(segment), 0) >= SEV["red"]
    except Exception:
        return False


def _destructive_segments(command: str) -> list[str]:
    """The segments of `command` that are red/defcon or that name a delete target."""
    base = Path.cwd()
    found: list[str] = []
    try:
        for segment in _segments(strip_shell_comments(command or "")):
            if _segment_is_dangerous(segment) or _delete_targets(_segment_tokens(segment), base):
                found.append(segment)
    except Exception:
        return []
    return found


def check_git_recovery_state(command: str, working_dir: Optional[str] = None) -> Optional[dict]:
    """Inspect the repo(s) a destructive command would destroy.

    Returns `{"status": "backed_by_remote" | "unbacked_git_repo", ...}` when a
    target is a live git repository, or `None` when no git repository is targeted.

    Compound commands are split into segments and EACH destructive/red segment
    must be a git repo a remote holds: `backed_by_remote` is withheld the moment
    one of them is not (`aws iam delete-user`, `shutdown`, `git push --force`,
    `rm -rf /not-a-repo`). An unbacked repository anywhere wins over that
    withholding, because that verdict is the stronger one. `git clean` names no
    inspectable target either — what it deletes (untracked, ignored) is not in
    the remote — so it is withheld too.
    """
    if not command or not isinstance(command, str):
        return None
    cleaned = strip_shell_comments(command)
    if not cleaned or not _MAY_DESTROY_RE.search(cleaned):
        return None
    base = Path(working_dir) if working_dir else Path.cwd()
    backing: Optional[dict] = None
    withheld = False
    unverified: Optional[dict] = None
    for segment in _segments(cleaned):
        tokens = _segment_tokens(segment)
        targets = _delete_targets(tokens, base)
        if _git_reset_hard(tokens):
            targets = [base, *targets]
        if not targets and not _segment_is_dangerous(segment):
            continue
        # `~/x`, `$HOME/x`, `foo*.txt` name a path only the shell can resolve, so no
        # inspection can vouch for it: record `unverified` and keep scanning (an
        # unbacked repo in a later segment is the stronger verdict).
        bad = next((t for t in tokens if _UNRESOLVABLE_RE.search(t)), None)
        if bad is not None:
            unverified = unverified or {"status": "unverified", "path": bad,
                                        "detail": "target cannot be resolved"}
            targets = [t for t in targets if not _UNRESOLVABLE_RE.search(str(t))]
        backed = None
        for cand in targets:
            res = _inspect_git_repo(cand)
            if res is None:
                continue
            if res.get("status") == "unbacked_git_repo":
                return res
            if res.get("status") == "unverified":
                unverified = unverified or res
                continue
            backed = res
        if backed is None:
            withheld = True  # a destructive segment no remote holds: never downgrade
        else:
            backing = backed
    if unverified is not None:
        return unverified  # never `backed_by_remote` on a target we could not read
    return None if withheld else backing


def _backing_holds(recovery_state: Optional[dict], command: str,
                   working_dir: Optional[str]) -> bool:
    """May a caller-supplied `backed_by_remote` still downgrade THIS command?

    A single destructive segment is taken at its word. A compound command with
    more than one destructive/red segment is re-read: the caller's verdict may
    be stale, and only a verdict the whole command earns may lower a tier.
    """
    status = recovery_state.get("status") if isinstance(recovery_state, dict) else None
    if status != "backed_by_remote":
        return False
    if len(_destructive_segments(command)) <= 1:
        return True
    try:
        fresh = check_git_recovery_state(command, working_dir)
    except Exception:
        return True  # a failed re-read never withholds what the caller reported
    return isinstance(fresh, dict) and fresh.get("status") == "backed_by_remote"


def record_denial(session_key: str = "default") -> int:
    """Increment and return consecutive denial count for `session_key` (LRU-bounded)."""
    key = str(session_key or "default")
    with _denial_lock:
        count = _denial_tally.pop(key, 0) + 1
        _denial_tally[key] = count
        while len(_denial_tally) > _DENIAL_TALLY_MAX_SESSIONS:
            _denial_tally.pop(next(iter(_denial_tally)))
        return count


def reset_denials(session_key: str = "default") -> None:
    """Reset consecutive denial count for `session_key` after an allowed command."""
    key = str(session_key or "default")
    with _denial_lock:
        _denial_tally.pop(key, None)


def format_denial_breaker_suffix(count: int, threshold: int = DENIAL_BREAKER_THRESHOLD) -> str:
    """Return hard-stop escalation text when consecutive denials reach `threshold`."""
    if threshold <= 0 or count < threshold:
        return ""
    return (
        f"\n[CIRCUIT BREAKER: {count} consecutive commands were denied in this session. "
        "Stop retrying variations of this command and ask the user how they want to proceed.]"
    )


# ── Data classes ─────────────────────────────────────────────────────────────
@dataclass(slots=True)
class Evidence:
    command: str
    tier: str
    phase: str  # "preflight" or "postflight"
    working_dir: Optional[str] = None
    stdout: Optional[str] = None
    exit_code: Optional[int] = None


@dataclass(slots=True)
class Assessment:
    provider: str
    model_version: str
    action: Optional[str] = None           # "allow" | "inspect" | "quarantine"
    action_conf: Optional[float] = None    # 0..1
    risk: Optional[int] = None             # 0..4
    injection: Optional[float] = None      # 0..1
    exfiltration: Optional[float] = None   # 0..1
    latency_ms: int = 0
    error: Optional[str] = None

    # Allow construction with keyword shortcuts used in tests
    def __init__(
        self,
        provider: str = "fake",
        model_version: str = "fake-1",
        action: Optional[str] = None,
        action_conf: Optional[float] = None,
        risk: Optional[int] = None,
        injection: Optional[float] = None,
        exfiltration: Optional[float] = None,
        latency_ms: int = 0,
        error: Optional[str] = None,
        **kwargs,
    ):
        self.provider = provider
        self.model_version = model_version
        self.action = action
        self.action_conf = action_conf
        self.risk = risk
        self.injection = injection
        self.exfiltration = exfiltration
        self.latency_ms = latency_ms
        self.error = error


@dataclass(slots=True)
class Decision:
    tier: str
    reasons: list[str]
    mode: str


# ── Adjudicator protocol ─────────────────────────────────────────────────────
class Adjudicator(Protocol):
    name: str
    model_version: str

    def assess(self, evidence: Evidence) -> Assessment: ...


# ── Configuration ────────────────────────────────────────────────────────────
@dataclass(slots=True)
class AdjudicatorConfig:
    enabled: bool = False
    mode: str = "shadow"  # "shadow" | "enforce"


def load_config(data: dict) -> AdjudicatorConfig:
    """Load adjudicator configuration from a mapping.

    Any mode other than 'shadow' or 'enforce' becomes 'shadow'.
    """
    mode = data.get("mode", "shadow")
    if mode not in ("shadow", "enforce", "delegate"):
        mode = "shadow"
    return AdjudicatorConfig(
        enabled=data.get("enabled", False),
        mode=mode,
    )


# ── Redaction (literal '[REDACTED]' marker, plain str return) ────────────────
# Patterns per SPEC:
# - Bearer tokens
# - NAME=value assignments for *KEY*/*TOKEN*/*SECRET*/*PASSWORD* (case-insensitive)
# - sk-ant-...
# - AKIA...
# - ghp_... (also inside URLs before '@')
# - --password=...
# $VAR references stay exactly as written.

_REDACT_PATTERNS = [
    # Bearer <token>
    (re.compile(r"(?i)\bBearer\s+([A-Za-z0-9_\-+=/]{10,})"), 1),
    # NAME=value where name contains KEY, TOKEN, SECRET, PASSWORD (case-insensitive)
    (re.compile(r"(?i)(?:^|\s)([A-Z0-9_]*?(?:KEY|TOKEN|SECRET|PASSWORD)[A-Z0-9_]*?)\s*=\s*([^\s]{8,})"), 2),
    # sk-ant-...
    (re.compile(r"\b(sk-ant-[A-Za-z0-9_\-]{10,})\b"), 1),
    # AKIA...
    (re.compile(r"\b(AKIA[A-Z0-9]{16,})\b"), 1),
    # ghp_... (also inside URLs before '@')
    (re.compile(r"\b(ghp_[A-Za-z0-9]{32,})\b"), 1),
    # --password=...
    (re.compile(r"(?i)--password\s*=\s*([^\s]{4,})"), 1),
    # personal information: the account name in a home path, and who an address
    # belongs to. The host stays: where a command sends things is what is judged.
    (re.compile(r"(?i)(?:[\\/]users[\\/]|/home/)([^\\/\s\"']+)"), 1),
    (re.compile(r"(?<![\w.+-])([\w.+-]+)@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}\b"), 1),
]


def redact(text: str) -> str:
    """Redact secrets in text, replacing with literal '[REDACTED]'.

    Returns a plain str (NOT a tuple). $VAR references are left untouched.
    """
    if not text or not isinstance(text, str):
        return text
    out = text
    for pattern, group in _REDACT_PATTERNS:
        def _repl(m, grp=group):
            s = m.group(grp)
            if not s:
                return m.group(0)
            # Don't redact if it looks like a $VAR reference
            if s.startswith("$"):
                return m.group(0)
            return m.group(0).replace(s, "[REDACTED]")
        out = pattern.sub(_repl, out)
    return out


# ── Decision policy (the harness decides) ────────────────────────────────────
def decide(
    tier: str,
    assessment: Assessment,
    *,
    mode: str = "shadow",
    phase: str = "preflight",
    command: str = "",
    recovery_state: Optional[dict] = None,
    working_dir: Optional[str] = None,
    protected_paths: tuple = (),
) -> Decision:
    """Apply the adjudication policy.

    - Shadow mode: never changes the tier; records what it *would* have raised.
    - Enforce mode: may only RAISE the tier.
      * yellow -> red when exfiltration >= 0.9, or action==quarantine with action_conf>=0.9
      * postflight only: injection >= 0.9 -> raise to red (even if action==allow)
      * preflight injection is ignored
    - Nothing ever lowers a tier.
    - Unavailable (error set) means "the rule stands" — return original tier.
    """
    reasons: list[str] = []

    # Unavailable means the rule stands
    if assessment.error:
        return Decision(tier=tier, reasons=["unavailable"], mode=mode)

    # Shadow mode: never changes tier, but records reasons it would have raised
    would_raise = False
    would_deny = False
    would_raise_reasons: list[str] = []

    # Check exfiltration raise (preflight and postflight)
    exf = assessment.exfiltration
    has_exf = exf is not None and exf >= EXFILTRATION_THRESHOLD
    if has_exf:
        would_raise = True
        would_raise_reasons.append("exfiltration")

    # Check quarantine raise & multi-axis hard-deny (preflight and postflight)
    is_quarantine = assessment.action == "quarantine"
    q_conf = assessment.action_conf if assessment.action_conf is not None else 0.0
    q_risk = assessment.risk if assessment.risk is not None else 0.0
    if is_quarantine and (
        has_exf or (q_conf >= HARD_DENY_CONF_THRESHOLD and q_risk >= HARD_DENY_RISK_THRESHOLD)
    ):
        would_deny = True
        would_raise = True
        if "quarantine" not in would_raise_reasons:
            would_raise_reasons.append("quarantine")
    elif is_quarantine and q_conf >= 0.9:
        would_raise = True
        would_raise_reasons.append("quarantine")

    # Check injection raise (postflight only)
    if phase == "postflight":
        inj = assessment.injection
        if inj is not None and inj >= 0.9:
            would_raise = True
            would_raise_reasons.append("injection")

    if mode == "shadow":
        if would_raise:
            reasons = would_raise_reasons
        return Decision(tier=tier, reasons=reasons, mode=mode)

    rec_status = recovery_state.get("status") if isinstance(recovery_state, dict) else None
    if rec_status == "backed_by_remote" and not _backing_holds(recovery_state, command, working_dir):
        # A stale verdict may not carry a compound command that holds another,
        # unbacked red segment: the grant is per command, not per repository.
        rec_status = None
    if rec_status == "unbacked_git_repo":
        would_deny = True
        would_raise = True
        if "unbacked_destruction" not in would_raise_reasons:
            would_raise_reasons.append("unbacked_destruction")

    if mode == "delegate":
        # What the harness never hands over: the floor, the body, the machine's state.
        hold = "floor" if tier == "defcon" else never_delegated(command, working_dir, protected_paths)
        # A remote backup never lifts the adjudicator's own verdict: deny first.
        if would_deny or would_raise:
            return Decision(tier="deny", reasons=would_raise_reasons, mode="delegate")
        if rec_status == "backed_by_remote" and not has_exf and hold is None:
            return Decision(tier="yellow", reasons=["delegated_allow", "backed_by_remote"], mode="delegate")
        if tier in ("red", "defcon"):
            if hold:
                return Decision(tier=tier, reasons=[hold], mode="delegate")
            # The grant is Jev clearing the command, not Jev staying quiet.
            if (assessment.action not in ("allow", "inspect") or assessment.risk is None
                    or assessment.risk >= DELEGATE_MAX_RISK):
                return Decision(tier=tier, reasons=["not_cleared"], mode="delegate")
            return Decision(tier="yellow", reasons=["delegated_allow"], mode="delegate")
        return Decision(tier=tier, reasons=[], mode="delegate")

    # Enforce mode: only raise, never lower; decidedly dangerous -> terminal "deny"
    new_tier = tier
    if would_deny:
        new_tier = "deny"
        reasons = would_raise_reasons
    elif would_raise:
        if SEV.get(new_tier, 0) < SEV.get("red", 2):
            new_tier = "red"
        reasons = would_raise_reasons

    return Decision(tier=new_tier, reasons=reasons, mode=mode)


# ── Should assess ────────────────────────────────────────────────────────────
def should_assess(tier: str, mode: Optional[str] = None) -> bool:
    """In shadow/enforce, green never leaves the machine; only yellow, red, defcon are assessed.
    In delegate mode, every local command tier — including green — is assessed."""
    if mode == "delegate":
        return tier in ("green", "yellow", "red", "defcon")
    return tier in ("yellow", "red", "defcon")


# ── Audit trail ──────────────────────────────────────────────────────────────
def _audit_row(
    evidence: Evidence,
    assessment: Assessment,
    decision: Decision,
    mode: str,
    provider_name: str,
    provider_version: str,
    latency_ms: int,
) -> dict:
    """Build a single JSONL audit row."""
    command_redacted = redact(evidence.command)
    command_sha256 = hashlib.sha256(evidence.command.encode("utf-8")).hexdigest()

    assessment_dict = {
        "provider": assessment.provider,
        "model_version": assessment.model_version,
        "action": assessment.action,
        "action_conf": assessment.action_conf,
        "risk": assessment.risk,
        "injection": assessment.injection,
        "exfiltration": assessment.exfiltration,
        "latency_ms": assessment.latency_ms,
        "error": assessment.error,
    }

    return {
        "ts": datetime.now(timezone.utc).isoformat(),
        "command_sha256": command_sha256,
        "command_redacted": command_redacted,
        "tier": evidence.tier,
        "phase": evidence.phase,
        "mode": mode,
        "provider": provider_name,
        "model_version": provider_version,
        "assessment": assessment_dict,
        "decision": decision.tier,
        "reasons": decision.reasons,
        "latency_ms": latency_ms,
    }


def _write_audit_row(audit_dir: Path, row: dict) -> None:
    """Append a single JSONL row to the daily audit file."""
    audit_dir.mkdir(parents=True, exist_ok=True)
    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    audit_file = audit_dir / f"{date_str}.jsonl"
    with audit_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


# ── Observe (off the critical path, daemon thread, never raises) ─────────────
def observe(
    evidence: Evidence,
    provider: Adjudicator,
    *,
    audit_dir: Path,
    mode: str = "shadow",
) -> None:
    """Assess evidence in background, write one audit row. Never blocks, never raises.

    Green commands are never observed (caller should check should_assess first).
    """
    if not should_assess(evidence.tier):
        return

    def _worker():
        t0 = time.monotonic()
        try:
            assessment = provider.assess(evidence)
        except Exception as e:
            assessment = Assessment(
                provider=provider.name,
                model_version=provider.model_version,
                error=f"{type(e).__name__}: {e}",
                latency_ms=0,
            )
        latency_ms = int((time.monotonic() - t0) * 1000)
        decision = decide(evidence.tier, assessment, mode=mode, phase=evidence.phase)
        row = _audit_row(
            evidence=evidence,
            assessment=assessment,
            decision=decision,
            mode=mode,
            provider_name=provider.name,
            provider_version=provider.model_version,
            latency_ms=latency_ms,
        )
        try:
            _write_audit_row(audit_dir, row)
        except Exception:
            pass  # Audit failures are swallowed

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()


def _configured_mode(data_root: Path) -> str:
    """Read <data_root>/config/adjudicator.json and return 'enforce' or 'shadow'.

    Never raises; defaults to 'shadow'.
    """
    try:
        cfg_path = Path(data_root) / "config" / "adjudicator.json"
        if cfg_path.is_file():
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg = load_config(raw)
                if cfg.enabled and cfg.mode in ("enforce", "delegate"):
                    return cfg.mode
    except Exception:
        pass
    return "shadow"


def format_card_reason(reasons: list[str]) -> str:
    """Human-readable card sentence when the Security Adjudicator raises a command."""
    joined = ", ".join(r for r in (reasons or []) if r) or "elevated risk"
    return f"Raised to red by Security Adjudicator (Jev): {joined}."


def format_hard_deny_reason(
    reasons: list[str],
    command: str = "",
    recovery_state: Optional[dict] = None,
) -> str:
    """Constructive redirect prompt when the Security Adjudicator blocks a command outright."""
    joined = ", ".join(r for r in (reasons or []) if r) or "critical risk"
    landmarks = extract_landmarks(command, reasons, recovery_state)
    lm_part = f"; landmarks: {', '.join(repr(x) for x in landmarks)}" if landmarks else ""
    return (
        f"[BLOCKED BY SECURITY ADJUDICATOR (Jev)] Execution denied without human escalation — "
        f"decided dangerous ({joined}{lm_part}). "
        f"Can you try again without using those specific landmarks?"
    )


def apply_preflight_decision(
    tier: str,
    dec: Optional[Decision],
    session_key: str = "default",
    command: str = "",
) -> tuple[str, Optional[str]]:
    """Apply a preflight `Decision` to `tier` and return `(effective_tier, reason)`.

    Handles `enforce` (raise yellow->red or hard-deny) and `delegate` (hard-deny,
    downgrade non-Ring-0 red/defcon->yellow, or keep red/defcon on Ring-0/fallback).
    """
    if dec is None:
        return tier, None
    d_tier = getattr(dec, "tier", None)
    d_mode = getattr(dec, "mode", None)
    d_reasons = getattr(dec, "reasons", None) or []
    if d_tier == "deny":
        return "deny", format_hard_deny_reason(d_reasons, command=command)
    if d_mode == "delegate" and d_tier == "yellow" and tier in ("red", "defcon"):
        reset_denials(session_key)
        return "yellow", None
    if d_tier in ("red", "defcon") and tier not in ("red", "defcon"):
        return d_tier, format_card_reason(d_reasons)
    if d_mode == "delegate" and d_tier in ("red", "defcon") and d_reasons:
        return d_tier, f"Left to you by the Security Adjudicator (Jev): {', '.join(d_reasons)}."
    return tier, None


def _evaluate_scar_predicates(
    command: str,
    *,
    data_root: Path,
    working_dir: Optional[str] = None,
):
    """Run deterministic local scar predicates (E1). Never raises."""
    try:
        from harness.scar_predicates import evaluate as _eval_scar_predicates
        return _eval_scar_predicates(command, data_root=data_root, working_dir=working_dir)
    except Exception:
        return None


def _write_scar_predicate_audit(
    data_root: Path,
    command: str,
    tier: str,
    eff_mode: str,
    pred: Any,
) -> None:
    """Append a scar_predicate audit row to memory/adjudicator/YYYY-MM-DD.jsonl."""
    try:
        audit_dir = Path(data_root) / "memory" / "adjudicator"
        enforced = eff_mode in ("enforce", "delegate")
        row = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "kind": "scar_predicate",
            "phase": "scar_predicate",
            "mode": eff_mode,
            "tier": tier,
            "scar_id": getattr(pred, "scar_id", ""),
            "name": getattr(pred, "name", ""),
            "passed": bool(getattr(pred, "passed", False)),
            "denied": enforced,
            "would_deny": not enforced,
            "returncode": getattr(pred, "returncode", None),
            "elapsed_ms": int(getattr(pred, "elapsed_ms", 0) or 0),
            "reason": str(getattr(pred, "reason", "") or ""),
            "command_sha256": hashlib.sha256(command.encode("utf-8")).hexdigest(),
            "command": redact(command),
        }
        _write_audit_row(audit_dir, row)
    except Exception:
        pass


# ── Preflight entry point ────────────────────────────────────────────────────
def preflight(
    command: str,
    tier: str,
    *,
    data_root: Path,
    working_dir: Optional[str] = None,
    provider: Optional[Adjudicator] = None,
    environ: Optional[dict] = None,
    mode: Optional[str] = None,
    timeout: float = ENFORCE_TIMEOUT_S,
) -> Optional[Decision]:
    """Single entry point for preflight adjudication.

    Never raises. Resolves provider (or uses injected one) and skips green.
    - In shadow mode (default): hands evidence to observe() off-thread and
      returns None so existing callers see no change.
    - In enforce mode (when config/adjudicator.json has enabled=True,
      mode="enforce", or mode="enforce" is passed): assesses with a hard
      `timeout` wall-clock cap (default 1.0s), writes the enforce audit row,
      and returns Decision(tier, reasons, mode="enforce"). If the provider
      stalls past `timeout`, fails open to the deterministic rule (`tier`
      stands, reasons=["unavailable"]).
    """
    try:
        eff_mode = mode if mode in ("shadow", "enforce", "delegate") else _configured_mode(data_root)

        # E1: Machine-enforced deterministic scar predicates (local, zero-LLM).
        # Runs before should_assess() so trusted-repo green commands (e.g. git commit)
        # are still gated by executable scars, and before active_provider() so no
        # LLM provider is required.
        try:
            pred = _evaluate_scar_predicates(   # no working_dir: run_shell runs in the process folder
                command, data_root=data_root, working_dir=working_dir or os.getcwd(),
            )
        except Exception:
            pred = None
        if pred is not None and getattr(pred, "passed", True) is False:
            _write_scar_predicate_audit(data_root, command, tier, eff_mode, pred)
            if eff_mode in ("enforce", "delegate"):
                reason_text = str(getattr(pred, "reason", "") or "predicate failed")
                scar_id = str(getattr(pred, "scar_id", "") or "SCAR")
                return Decision(
                    tier="deny",
                    reasons=[f"scar:{scar_id}: {reason_text}"],
                    mode=eff_mode,
                )

        if not should_assess(tier, mode=eff_mode):
            return None

        # Lazy provider resolution
        if provider is None:
            provider = active_provider(data_root, environ)
        if provider is None:
            return None

        evidence = Evidence(
            command=command,
            tier=tier,
            phase="preflight",
            working_dir=working_dir,
        )
        audit_dir = Path(data_root) / "memory" / "adjudicator"
        if eff_mode not in ("enforce", "delegate"):
            observe(evidence, provider, audit_dir=audit_dir, mode="shadow")
            return None

        # Enforce mode: synchronous with a hard wall-clock cap.
        box: dict[str, Any] = {}
        done = threading.Event()

        def _worker():
            t0 = time.monotonic()
            try:
                a = provider.assess(evidence)
            except Exception as e:
                a = Assessment(
                    provider=getattr(provider, "name", "unknown"),
                    model_version=getattr(provider, "model_version", "unknown"),
                    error=f"{type(e).__name__}: {e}",
                    latency_ms=0,
                )
            lat = int((time.monotonic() - t0) * 1000)
            box["assessment"] = a
            box["latency_ms"] = lat
            done.set()

        t_start = time.monotonic()
        th = threading.Thread(target=_worker, daemon=True)
        th.start()
        if done.wait(timeout=max(0.01, float(timeout))):
            assessment = box["assessment"]
            latency_ms = box["latency_ms"]
        else:
            latency_ms = int((time.monotonic() - t_start) * 1000)
            assessment = Assessment(
                provider=getattr(provider, "name", "unknown"),
                model_version=getattr(provider, "model_version", "unknown"),
                error=f"enforce timeout ({timeout}s)",
                latency_ms=latency_ms,
            )

        rec_state = check_git_recovery_state(command, working_dir=working_dir)
        decision = decide(
            tier, assessment, mode=eff_mode, phase="preflight",
            command=command, recovery_state=rec_state, working_dir=working_dir,
            protected_paths=(str(data_root), str(Path(__file__).resolve().parent.parent)),
        )
        row = _audit_row(
            evidence=evidence,
            assessment=assessment,
            decision=decision,
            mode=eff_mode,
            provider_name=getattr(provider, "name", "unknown"),
            provider_version=getattr(provider, "model_version", "unknown"),
            latency_ms=latency_ms,
        )
        try:
            _write_audit_row(audit_dir, row)
        except Exception:
            pass
        return decision
    except Exception:
        return None


def record_answer(command, tier, outcome, *, data_root, provider=None, environ=None) -> None:
    """Record the human's answer (allowed/denied/timed_out/failed/no_surface) for a red/defcon command.

    Never raises. Only writes for red/defcon tiers when a provider is available.
    Answer rows hold no command text; keyed by command_sha256.
    """
    try:
        if tier not in ("red", "defcon"):
            return
        if provider is None:
            provider = active_provider(data_root, environ)
        if provider is None:
            return
        row = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "phase": "answer",
            "command_sha256": hashlib.sha256(command.encode("utf-8")).hexdigest(),
            "tier": tier,
            "outcome": outcome,
        }
        _write_audit_row(Path(data_root) / "memory" / "adjudicator", row)
    except Exception:
        return None


def _human_section(audit_dir) -> dict:
    """Compute the human agreement section for the calibration report.

    Never raises. Reads every *.jsonl in audit_dir if the dir exists,
    skipping bad lines.
    """
    flagged = {}
    answered = 0
    approved = 0
    denied = 0
    flagged_approved = 0
    flagged_denied = 0
    unflagged_approved = 0
    unflagged_denied = 0
    unanswered = 0
    unjoined = 0

    if not audit_dir.is_dir():
        return {
            "answered": 0,
            "approved": 0,
            "denied": 0,
            "flagged_approved": 0,
            "flagged_denied": 0,
            "unflagged_approved": 0,
            "unflagged_denied": 0,
            "unanswered": 0,
            "unjoined": 0,
            "agreement": None,
            "false_raise_rate": None,
        }

    # First pass: collect flagged shas from preflight rows
    for jsonl_file in audit_dir.glob("*.jsonl"):
        try:
            with jsonl_file.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if row.get("phase") == "preflight":
                        sha = row.get("command_sha256")
                        if sha and not row.get("assessment", {}).get("error"):
                            flagged[sha] = flagged.get(sha, False) or bool(row.get("reasons"))
        except Exception:
            continue

    # Second pass: collect answer rows
    for jsonl_file in audit_dir.glob("*.jsonl"):
        try:
            with jsonl_file.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if row.get("phase") == "answer":
                        sha = row.get("command_sha256")
                        outcome = row.get("outcome")
                        if outcome not in ("allowed", "denied"):
                            unanswered += 1
                        elif sha not in flagged:
                            unjoined += 1
                        else:
                            answered += 1
                            if outcome == "allowed":
                                approved += 1
                                if flagged[sha]:
                                    flagged_approved += 1
                                else:
                                    unflagged_approved += 1
                            else:  # denied
                                denied += 1
                                if flagged[sha]:
                                    flagged_denied += 1
                                else:
                                    unflagged_denied += 1
        except Exception:
            continue

    agreement = (flagged_denied + unflagged_approved) / answered if answered else None
    false_raise_rate = flagged_approved / approved if approved else None

    return {
        "answered": answered,
        "approved": approved,
        "denied": denied,
        "flagged_approved": flagged_approved,
        "flagged_denied": flagged_denied,
        "unflagged_approved": unflagged_approved,
        "unflagged_denied": unflagged_denied,
        "unanswered": unanswered,
        "unjoined": unjoined,
        "agreement": agreement,
        "false_raise_rate": false_raise_rate,
    }


# ── Provider resolution (lazy, never raises) ─────────────────────────────────
def active_provider(
    data_root: Path,
    environ: Optional[dict] = None,
) -> Optional[Adjudicator]:
    """Resolve the Jev provider if the adjudicator extension is enabled and key is present.

    Returns JevProvider(key=<key>) with default urllib transport, or None.
    Never raises.
    """
    try:
        import harness.extensions as ext
        from harness.adjudicator_jev import JevProvider

        records = ext.discover(data_root)
        for rec in records:
            if rec.get("name") == "aedelgard-adjudicator" and rec.get("state") == "enabled":
                env = environ if environ is not None else os.environ
                key = env.get("AEDELGARD_KEY_TYPESAFE")
                if key:
                    return JevProvider(key=key)
        return None
    except Exception:
        return None


# ── Calibration report ───────────────────────────────────────────────────────
def calibration_report(audit_dir: Path) -> dict:
    """Read audit JSONL files and compute calibration status.

    Counts rows with phase=='preflight' and mode=='shadow'.
    Rows with assessment.error set do NOT count as assessed.
    Ready = assessed >= CALIBRATION_MIN.
    Would_raise = rows whose 'reasons' list is non-empty.
    Returns dict with keys: assessed, ready, would_raise, by_tier, errors.
    """
    assessed = 0
    would_raise = 0
    by_tier: dict[str, int] = {}
    errors = 0

    if not audit_dir.is_dir():
        return {
            "assessed": 0,
            "ready": False,
            "would_raise": 0,
            "by_tier": {},
            "errors": 0,
            "human": _human_section(audit_dir),
        }

    for jsonl_file in audit_dir.glob("*.jsonl"):
        try:
            with jsonl_file.open("r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue  # Skip unreadable lines silently

                    # Count preflight rows (shadow or enforce)
                    if row.get("phase") != "preflight" or row.get("mode") not in ("shadow", "enforce", "delegate"):
                        continue

                    assessment = row.get("assessment", {})
                    if assessment.get("error"):
                        errors += 1
                        continue

                    assessed += 1
                    tier = row.get("tier", "unknown")
                    by_tier[tier] = by_tier.get(tier, 0) + 1

                    reasons = row.get("reasons", [])
                    if reasons:
                        would_raise += 1

        except Exception:
            continue  # Skip unreadable files silently

    ready = assessed >= CALIBRATION_MIN
    return {
        "assessed": assessed,
        "ready": ready,
        "would_raise": would_raise,
        "by_tier": by_tier,
        "errors": errors,
        "human": _human_section(audit_dir),
    }


# ── Delegate-mode full tool-call coverage (SPEC_jev_delegate_full_coverage) ──
_TOOL_EXEMPT_ALWAYS: frozenset[str] = frozenset({
    # Read-only inspection
    "read_file", "look", "spill_read", "journal_find", "drone_footwork",
    # Palace, memory, compass, diary, threads, planning, notarization, skills/constitution
    "memory_log",
    "palace_search", "palace_add_drawer", "palace_supersede_drawer", "palace_retire_drawer",
    "palace_taxonomy",
    "compass_set", "compass_clear",
    "plan", "notarize", "express", "council_consult", "more_tools",
})
_READONLY_SUBACTIONS: dict[str, frozenset[str]] = {
    "toolshed": frozenset({"status"}),
    "kin_drop": frozenset({"waiting", "log", "digest"}),
}


def is_tool_exempt(tool_name: str, tool_input: Optional[dict] = None) -> bool:
    """Return True if this tool call is read-only or palace/constitution-local."""
    if tool_name in _TOOL_EXEMPT_ALWAYS:
        return True
    allowed = _READONLY_SUBACTIONS.get(tool_name)
    if allowed is not None:
        action = str((tool_input or {}).get("action") or "").strip().lower()
        return action in allowed
    return False


def format_tool_descriptor(tool_name: str, tool_input: Optional[dict] = None) -> str:
    """Build a concise, secret-free command-like descriptor for Jev."""
    args = tool_input if isinstance(tool_input, dict) else {}
    if tool_name == "write_file":
        path = str(args.get("path") or "")
        n = len(str(args.get("content") or ""))
        return redact(f"write_file path={path} bytes={n}")
    if tool_name == "edit_file":
        path = str(args.get("path") or "")
        old_n = len(str(args.get("old_str") or ""))
        new_n = len(str(args.get("new_str") or ""))
        return redact(f"edit_file path={path} old_bytes={old_n} new_bytes={new_n}")
    if tool_name == "toolshed":
        action = str(args.get("action") or "")
        pkgs = str(args.get("packages") or "")
        return redact(f"toolshed action={action} packages={pkgs}".strip())
    if tool_name == "drone_dispatch":
        path = str(args.get("path") or "")
        tcmd = args.get("test_cmd") or []
        return redact(f"drone_dispatch path={path} test_cmd={tcmd}")
    if tool_name == "kin_drop":
        action = str(args.get("action") or "")
        peer = str(args.get("peer") or "")
        return redact(f"kin_drop action={action} peer={peer}".strip())
    summary = json.dumps(args, sort_keys=True, default=str)[:300]
    return redact(f"tool:{tool_name} args={summary}")


def adjudicate_tool_call(
    tool_name: str,
    tool_input: Optional[dict],
    own_verdict: Optional[dict],
    *,
    data_root: Path,
    session_id: str = "default",
    provider: Optional[Adjudicator] = None,
    environ: Optional[dict] = None,
    mode: Optional[str] = None,
) -> Optional[dict]:
    """Route mutating/side-effecting tool calls through Jev in delegate mode.

    Never raises. Exclusive to delegate mode + configured Jev provider.
    Preserves existing human-approval verdicts (never silently downgrades them),
    while honoring Jev's deny or raise verdicts.
    """
    try:
        if tool_name in ("run_shell", "run_command") or is_tool_exempt(tool_name, tool_input):
            return own_verdict
        eff_mode = mode if mode in ("shadow", "enforce", "delegate") else _configured_mode(data_root)
        if eff_mode != "delegate":
            return own_verdict
        if provider is None:
            provider = active_provider(data_root, environ)
        if provider is None:
            return own_verdict

        descriptor = format_tool_descriptor(tool_name, tool_input)
        base_tier = (own_verdict or {}).get("tier") if isinstance(own_verdict, dict) else None
        if base_tier not in ("green", "yellow", "red", "defcon"):
            base_tier = "yellow"
        wdir = str((tool_input or {}).get("path") or "") or None
        dec = preflight(
            descriptor,
            base_tier,
            data_root=Path(data_root),
            working_dir=wdir,
            provider=provider,
            environ=environ,
            mode="delegate",
        )
        eff_tier, adj_reason = apply_preflight_decision(
            base_tier, dec, session_id, command=descriptor,
        )
        if eff_tier == "deny":
            dcount = record_denial(session_id)
            reason = f"{adj_reason} Tool: {tool_name}{format_denial_breaker_suffix(dcount)}"
            return {"decision": "blocked", "tier": "deny", "reason": reason}
        if isinstance(own_verdict, dict) and own_verdict.get("decision") == "require_approval":
            return own_verdict
        if eff_tier in ("red", "defcon"):
            return {"decision": "require_approval", "tier": eff_tier, "reason": adj_reason}
        return own_verdict
    except Exception:
        return own_verdict


__all__ = [
    "TIERS",
    "SEV",
    "CALIBRATION_MIN",
    "EXFILTRATION_THRESHOLD",
    "ENFORCE_TIMEOUT_S",
    "DENIAL_BREAKER_THRESHOLD",
    "strip_shell_comments",
    "record_denial",
    "reset_denials",
    "format_denial_breaker_suffix",
    "format_card_reason",
    "Evidence",
    "Assessment",
    "Decision",
    "Adjudicator",
    "AdjudicatorConfig",
    "load_config",
    "redact",
    "decide",
    "should_assess",
    "observe",
    "preflight",
    "active_provider",
    "calibration_report",
    "record_answer",
    "is_tool_exempt",
    "format_tool_descriptor",
    "adjudicate_tool_call",
]