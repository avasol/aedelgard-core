"""The /repo organ — a registry of trusted repositories and the GitHub account
each one pushes with.

Pure stdlib plus three siblings:

* ``harness.keyring``    — where named GitHub accounts live (sealed ring)
* ``harness.local_keyring`` — the device-local sealed ring a body boots from
* ``harness.safety``     — Trusted Workspace Roots (the classification gate)

A record is bound to a working tree. Inside that tree, local git iteration
steps down to green (harness.safety), and a git command that reaches the
network gets an EPHEMERAL ``GIT_ASKPASS`` minted for the bound account's
token — never a global ``GH_TOKEN`` / ``GITHUB_TOKEN``, and never leaked into
an unbound directory or a non-git command.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import subprocess
import tempfile
from pathlib import Path
from typing import Iterator

from harness import compass
from harness import keyring
from harness import local_keyring
from harness import safety

REPOS_FILE = "config/repos.json"

# A git invocation anywhere at the start of a shell segment.
_GIT_CALL = re.compile(r"(^|[;&|]\s*)git\b")


def load_active_ring(dotenv_path) -> dict:
    """The active keyring for a body's ``.env``: the device-local ring when it
    holds any GitHub account, otherwise the synced ``keyring.enc`` cloud ring
    sealed under ``AEDELGARD_AEDK`` (env var, or read from the ``.env``)."""
    dotenv = Path(dotenv_path)
    try:
        ring = local_keyring.load(dotenv) if local_keyring.exists(dotenv) else {}
    except (ValueError, OSError):
        ring = {}
    if keyring.github_accounts(ring).get("accounts"):
        return ring
    aedk = os.environ.get("AEDELGARD_AEDK", "").strip()
    if not aedk and dotenv.exists():
        try:
            for line in dotenv.read_text(encoding="utf-8").splitlines():
                if line.startswith("AEDELGARD_AEDK="):
                    aedk = line.split("=", 1)[1].strip()
                    break
        except OSError:
            aedk = ""
    if aedk and keyring.keyring_path(dotenv).exists():
        try:
            cloud_ring = keyring.load(dotenv, aedk)
            return {**cloud_ring, **ring} if ring else cloud_ring
        except (ValueError, OSError):
            return ring
    return ring


def _repos_path(data_root) -> Path:
    return Path(data_root) / REPOS_FILE


def _read(data_root) -> list[dict]:
    p = _repos_path(data_root)
    if not p.exists():
        return []
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    repos = doc.get("repos") if isinstance(doc, dict) else None
    return [r for r in repos if isinstance(r, dict)] if isinstance(repos, list) else []


def _write(data_root, repos: list[dict]) -> None:
    p = _repos_path(data_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"repos": repos}, indent=2), encoding="utf-8")


def list_repos(data_root) -> list[dict]:
    """Every registered repo, in registration order."""
    return _read(data_root)


def _match_account(slug: str, ring: dict) -> str | None:
    """Auto-match the owner prefix of ``slug`` (e.g. ``avasol`` in
    ``avasol/aedelgard-body``) to a named account — by account key or by
    the account's ``user`` field."""
    owner = slug.split("/", 1)[0] if "/" in slug else slug
    if not owner:
        return None
    accounts = keyring.github_accounts(ring).get("accounts") or {}
    if owner in accounts:
        return owner
    for name, info in accounts.items():
        if isinstance(info, dict) and info.get("user") == owner:
            return name
    return None


def add_repo(data_root, slug: str, path, account: str | None = None,
             remote_url: str | None = None, heading: str | None = None,
             keyring_data: dict | None = None, check_exists: bool = True) -> dict:
    """Register a working tree as a trusted repo, bound to a GitHub account.

    Refuses a protected or unsafe root (``ValueError``). When ``account`` is
    None and ``keyring_data`` is provided, the owner prefix of ``slug`` is
    auto-matched against the named accounts.
    """
    # THE FLOOR first: an unsafe root refuses loudly, before anything is written.
    safety.register_trusted_repo(path)
    resolved = Path(path).resolve()
    if check_exists and not resolved.exists():
        raise ValueError(f"path does not exist: {path}")

    if account is None and keyring_data is not None:
        account = _match_account(slug, keyring_data)

    norm_heading = compass.slug(heading) if (heading and heading.strip()) else None

    rec = {
        "slug": slug,
        "path": str(resolved),
        "remote_url": remote_url or f"https://github.com/{slug}.git",
        "account": account,
        "trusted": True,
        "heading": norm_heading,
    }
    repos = _read(data_root)
    repos = [r for r in repos if r.get("slug") != slug]
    repos.append(rec)
    _write(data_root, repos)
    safety.register_trusted_repo(resolved)
    return rec


def remove_repo(data_root, slug: str) -> bool:
    """Unregister ``slug``. Files on disk are never touched."""
    repos = _read(data_root)
    kept = [r for r in repos if r.get("slug") != slug]
    removed = [r for r in repos if r.get("slug") == slug]
    if not removed:
        return False
    _write(data_root, kept)
    for r in removed:
        if r.get("path"):
            safety.unregister_trusted_repo(r["path"])
    return True


def set_repo_account(data_root, slug: str, account: str) -> dict:
    """Re-bind ``slug`` to ``account``. ``ValueError`` when unknown."""
    repos = _read(data_root)
    for r in repos:
        if r.get("slug") == slug:
            r["account"] = account
            _write(data_root, repos)
            return r
    raise ValueError(f"unknown repository: {slug!r}")


def set_repo_heading(data_root, slug: str, heading: str | None) -> dict:
    """Bind ``slug`` to a compass heading slug (``None``/``--clear`` clears it).

    ``ValueError`` when the repo is unknown. One heading may bind many repos
    (1-to-many shoulders); the heading is normalised with ``compass.slug``.
    """
    repos = _read(data_root)
    for r in repos:
        if r.get("slug") == slug:
            if heading and heading.strip() and heading.strip() != "--clear":
                r["heading"] = compass.slug(heading)
            else:
                r["heading"] = None
            _write(data_root, repos)
            return r
    raise ValueError(f"unknown repository: {slug!r}")


def repos_for_heading(data_root, heading: str) -> list[dict]:
    """Every registered repo bound to ``heading`` (by normalised slug)."""
    s = compass.slug(heading or "")
    return [r for r in list_repos(data_root)
            if compass.slug(r.get("heading") or "") == s]


def check_shoulder_guard(data_root, target_path, active_heading: str | None = None) -> str | None:
    """Refuse a mutation inside a repo bound to a DIFFERENT shoulder.

    Returns ``None`` when the mutation is permitted (no active heading, the
    path is outside every registered repo, the repo is unbound, or the repo's
    heading matches the active one). Otherwise a clear ``[COMPASS GUARD]``
    refusal naming the repo, its heading and the active heading.
    """
    if active_heading is None:
        try:
            c = compass.current()
        except Exception:
            c = None
        if c:
            active_heading = c.get("slug") or c.get("name")
    if not active_heading:
        return None
    rec = repo_for_path(data_root, target_path)
    if rec is None:
        return None
    repo_heading = rec.get("heading")
    if not repo_heading:
        return None
    if compass.slug(repo_heading) == compass.slug(active_heading):
        return None
    return (
        f"[COMPASS GUARD] Refused: {rec.get('slug')} is a repo bound to the "
        f"'{repo_heading}' heading, but the active compass heading is "
        f"'{active_heading}'. Mutating across shoulders is blocked — switch "
        f"the compass heading first (or clear the repo's binding)."
    )


def clone_repo(data_root, slug: str, path=None, account: str | None = None,
               remote_url: str | None = None, heading: str | None = None,
               keyring_data: dict | None = None) -> dict:
    """Clone ``slug`` into a working tree and register it as a trusted repo.

    The floor is checked FIRST (an unsafe/protected root raises ``ValueError``
    before any directory is created or git runs). Git authenticates with an
    EPHEMERAL ``GIT_ASKPASS`` minted for the resolved account's token — never
    a global ``GH_TOKEN`` / ``GITHUB_TOKEN`` — and the helper is unlinked even
    when the clone fails.
    """
    target = (Path(path) if path
              else Path(data_root) / "workspaces" / slug.split("/")[-1])
    # THE FLOOR first: an unsafe root refuses loudly, before anything is written.
    safety.register_trusted_repo(target)

    ring = keyring_data or {}
    if account is None:
        account = _match_account(slug, ring)
    if account is None:
        account = keyring.github_accounts(ring).get("default")

    url = remote_url or f"https://github.com/{slug}.git"

    if not (target / ".git").exists():
        env = os.environ.copy()
        env.pop("GH_TOKEN", None)
        env.pop("GITHUB_TOKEN", None)

        token = keyring.get_github_token(ring, account) if account else None
        if not token:
            dotenv = Path(data_root) / ".env"
            try:
                file_ring = load_active_ring(dotenv)
                token = keyring.get_github_token(file_ring, account) if account else None
            except (ValueError, OSError):
                token = None

        script = None
        try:
            if account and token:
                script = _write_askpass(token)
                env["GIT_ASKPASS"] = str(script)
                env["GIT_TERMINAL_PROMPT"] = "0"
            proc = subprocess.run(["git", "clone", url, str(target)],
                                  env=env, capture_output=True, text=True, timeout=120)
        finally:
            if script is not None:
                with contextlib.suppress(OSError):
                    script.unlink()

        if proc.returncode != 0:
            raise RuntimeError(f"git clone failed: {proc.stderr.strip()}")

    return add_repo(data_root, slug=slug, path=target, account=account,
                    remote_url=url, heading=heading, keyring_data=keyring_data,
                    check_exists=True)


def repo_for_path(data_root, working_dir) -> dict | None:
    """The registered repo whose tree contains ``working_dir``, or None."""
    if not working_dir:
        return None
    try:
        wd = Path(working_dir).resolve()
    except (OSError, ValueError):
        return None
    best = None
    for r in _read(data_root):
        p = r.get("path")
        if not p:
            continue
        try:
            rp = Path(p).resolve()
        except (OSError, ValueError):
            continue
        if wd == rp or rp in wd.parents:
            if best is None or len(rp.parts) > len(Path(best["path"]).parts):
                best = r
    return best


def _write_askpass(token: str, *, windows: bool | None = None) -> Path:
    """A helper that prints the token, deleted after use. On POSIX it is a
    0o700 ``#!/bin/sh`` script; on Windows a ``.cmd`` (no ``/bin/sh`` there)."""
    if windows is None:
        windows = (os.name == "nt")
    if windows:
        fd, name = tempfile.mkstemp(prefix=".aedelgard-askpass-", suffix=".cmd")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("@echo off\r\necho " + token + "\r\n")
        return Path(name)
    fd, name = tempfile.mkstemp(prefix=".aedelgard-askpass-")
    script = Path(name)
    try:
        os.fchmod(fd, 0o700)
    except (OSError, AttributeError):
        pass
    body = "#!/bin/sh\nprintf '%s\\n' " + shlex.quote(token) + "\n"
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(body)
    os.chmod(script, 0o700)
    return script


def _invokes_git(command: str) -> bool:
    return bool(command) and bool(_GIT_CALL.search(command))


@contextlib.contextmanager
def git_auth_env(data_root, working_dir, command: str) -> Iterator[dict]:
    """Yield an ephemeral git-auth environment for one subprocess call.

    Only mints ``GIT_ASKPASS`` when ``command`` invokes git, ``working_dir``
    is inside a registered repo with a non-empty account, and that account
    holds a token in the local ring. The script is deleted on exit; ``{}``
    is yielded in every other case. Never yields ``GH_TOKEN``/``GITHUB_TOKEN``.
    """
    script: Path | None = None
    try:
        if _invokes_git(command) and working_dir:
            rec = repo_for_path(data_root, working_dir)
            account = rec.get("account") if rec else None
            if account:
                dotenv = Path(data_root) / ".env"
                try:
                    ring = load_active_ring(dotenv)
                except (ValueError, OSError):
                    ring = {}
                token = keyring.get_github_token(ring, account)
                if token:
                    script = _write_askpass(token)
                    yield {"GIT_ASKPASS": str(script), "GIT_TERMINAL_PROMPT": "0"}
                    return
        yield {}
    finally:
        if script is not None:
            with contextlib.suppress(OSError):
                script.unlink()
