"""THE KEYCHAIN — what the sealed ring holds, shown masked; and a GitHub check.

``state`` describes every secret by name, kind and last four characters, never
the secret itself. ``secret`` returns one value, for the reveal route alone.
``check_github`` proves a GitHub token by asking GitHub directly: who it is,
its scopes and expiry, and what it may do on each repo bound to it. No model is
asked anything, so the check costs no prompt.

Checks are kept in <data>/github_checks.json with the token's last four
characters, never the token: a replaced token's old check no longer applies.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import httpx

from harness import key_health
from harness import keyring as kr
from harness import local_keyring as lk
from harness import repos as repos_mod

CHECKS_FILE = "github_checks.json"
TRANSPORT = None                       # tests hand in an httpx.MockTransport


def load_ring(dotenv: Path) -> tuple[dict, str]:
    """(the active ring, the aedk); a body with no aedk keeps a local ring."""
    aedk, _broker = kr.aedk_and_broker(dotenv, os.environ)
    if not aedk or lk.exists(dotenv):
        return lk.load(dotenv), aedk
    return kr.load(dotenv, aedk), aedk


def _tail(value: str) -> str:
    return value[-4:] if len(value or "") >= 8 else ""


def token_kind(token: str) -> str:
    if token.startswith("github_pat_"):
        return "fine-grained"
    if token.startswith("ghp_"):
        return "classic"
    if token.startswith(("gho_", "ghu_", "ghs_")):
        return "app"
    return "token"


def _label(slot: str, dotenv: Path) -> str:
    named = getattr(key_health, "_PROVIDERS", {}).get(slot)
    if named:
        return named
    try:
        from harness import provider_table
        row = provider_table.row(slot, dotenv)
    except Exception:
        row = None
    return (row or {}).get("label") or slot.title()


def _checks(root: Path) -> dict:
    try:
        data = json.loads((root / CHECKS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def state(dotenv: Path, data_root: Path) -> dict:
    ring, aedk = load_ring(dotenv)
    root = Path(dotenv).resolve().parent
    health = key_health.load(root)
    brain_slots = set(kr.provider_slots(dotenv))
    active = kr.active_brain(ring)
    brains, caps = [], []
    for slot, rec in ring.items():
        if slot.startswith("_") or slot == "github" or not isinstance(rec, dict):
            continue
        key = rec.get("key") or ""
        entry = {"slot": slot, "label": _label(slot, dotenv), "tail": _tail(key), "has_key": bool(key),
                 "model": rec.get("model") or "", "base_url": rec.get("base_url") or "",
                 "added_at": rec.get("added_at"), "health": health.get(slot)}
        if slot in brain_slots:
            brains.append({**entry, "active": slot == active})
        else:
            caps.append(entry)
    checks = _checks(root)
    gh = kr.github_accounts(ring)
    accounts, fresh = [], {}
    for name, info in gh["accounts"].items():
        token = (info or {}).get("token") or ""
        check = checks.get(name)
        if not isinstance(check, dict) or check.get("tail") != _tail(token):
            check = None
        else:
            fresh[name] = check
        accounts.append({"name": name, "user": info.get("user") or name, "host": info.get("host") or "github.com",
                         "scopes": info.get("scopes") or [], "tail": _tail(token), "kind": token_kind(token),
                         "added_at": info.get("added_at"), "check": check})
    repo_rows = []
    for r in repos_mod.list_repos(data_root):
        check = fresh.get(r.get("account") or "")
        repo_rows.append({"slug": r.get("slug"), "path": r.get("path"), "account": r.get("account"),
                          "heading": r.get("heading"),
                          "access": (check or {}).get("repos", {}).get(r.get("slug")),
                          "checked": (check or {}).get("checked")})
    return {"aedk": {"present": bool(aedk), "tail": _tail(aedk)},
            "local_keyring": lk.exists(dotenv) or not aedk,
            "brains": brains, "capabilities": caps,
            "github": {"default": gh["default"], "accounts": accounts},
            "repos": repo_rows}


def secret(dotenv: Path, kind: str, ident: str) -> str | None:
    """One secret by kind ("slot", "github", "aedk") and name, or None."""
    ring, aedk = load_ring(dotenv)
    if kind == "aedk":
        return aedk or None
    if kind == "github":
        return kr.get_github_token(ring, ident) if ident else None
    if kind == "slot" and ident and not ident.startswith("_") and ident != "github":
        rec = ring.get(ident)
        return (rec.get("key") or None) if isinstance(rec, dict) else None
    return None


def _api(host: str) -> str:
    return "https://api.github.com" if host in ("", "github.com") else f"https://{host}/api/v3"


def _access(perms: dict) -> str:
    if perms.get("admin"):
        return "admin"
    if perms.get("push"):
        return "push"
    return "read"


def check_github(token: str, host: str = "github.com", slugs=()) -> dict:
    """Who the token is, its scopes and expiry, and its access to each slug."""
    base = _api(host)
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    out = {"status": "ok", "reason": "", "login": "", "scopes": [], "expires": None,
           "kind": token_kind(token), "repos": {}}
    try:
        with httpx.Client(transport=TRANSPORT, timeout=10, headers=headers) as client:
            r = client.get(base + "/user")
            if r.status_code in (401, 403):
                return {**out, "status": "failed",
                        "reason": "GitHub rejected that token (invalid, expired or revoked). "
                                  "Make a new one at github.com → Settings → Developer settings."}
            if r.status_code != 200:
                return {**out, "status": "failed", "reason": f"GitHub answered HTTP {r.status_code}."}
            out["login"] = (r.json() or {}).get("login") or ""
            out["scopes"] = [s.strip() for s in (r.headers.get("X-OAuth-Scopes") or "").split(",") if s.strip()]
            out["expires"] = r.headers.get("github-authentication-token-expiration") or None
            for slug in slugs:
                rr = client.get(f"{base}/repos/{slug}")
                if rr.status_code == 200:
                    out["repos"][slug] = _access((rr.json() or {}).get("permissions") or {})
                elif rr.status_code in (403, 404):
                    out["repos"][slug] = "none"
                else:
                    out["repos"][slug] = "unknown"
    except httpx.HTTPError:
        return {**out, "status": "unreachable", "reason": "Could not reach GitHub."}
    return out


def test_account(dotenv: Path, data_root: Path, account: str) -> dict | None:
    """Check one named account against GitHub and keep the outcome."""
    ring, _ = load_ring(dotenv)
    info = kr.github_accounts(ring)["accounts"].get(account)
    token = (info or {}).get("token")
    if not token:
        return None
    slugs = [r["slug"] for r in repos_mod.list_repos(data_root) if r.get("account") == account and r.get("slug")]
    result = check_github(token, (info or {}).get("host") or "github.com", slugs)
    result["checked"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    root = Path(dotenv).resolve().parent
    checks = _checks(root)
    checks[account] = {**result, "tail": _tail(token)}
    (root / CHECKS_FILE).write_text(json.dumps(checks, indent=2), encoding="utf-8")
    return result
