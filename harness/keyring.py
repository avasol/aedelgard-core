"""The keyring — provider + capability keys as attachments beneath the aedk.

The key doctrine (sealed 2026-07-07): the Aedelgard key is THE DOOR — binary,
the membership root, the vault seal, the identity. Everything else attaches
BENEATH it. A provider key (sk-ant-, Gemini) makes the body think directly,
operator-blind; remove it and thinking falls back to the aedk relay. A
capability key (ElevenLabs, later) grows an organ. The aedk itself never
changes hands and never leaves.

Storage — sealed exactly like the mind, its own magic:

    AEDKRNG1 || salt(16) || nonce(12) || AES-256-GCM ciphertext

Key derivation: HKDF-SHA256(ikm=aedk, salt=salt, info=b"aedelgard-keyring-vault-v1").
The plaintext is a small JSON dict {slot_id: {key, added_at}} — "to us, it's
just another file of a few bytes." The sealed file (keyring.enc) lives next to
the .env, is NEVER packed into the mind zip, never exported, and syncs to the
broker's blind channel (/v1/sync/keyring) as ciphertext only.

Brain-blind ingestion (non-negotiable): keys enter through the local /keys
page — browser -> localhost -> this module. Never through chat: a secret
pasted into conversation would transit the thinking provider and land in
someone's prompt logs.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from harness import provider_table
from harness import fallback_ladder

log = logging.getLogger("aedelgard.keyring")

MAGIC = b"AEDKRNG1"
_SALT_LEN = 16
_NONCE_LEN = 12
_HKDF_INFO = b"aedelgard-keyring-vault-v1"

# Slots whose presence changes WHO carries the thinking. Since THE COMPATIBLE
# DIALECT (SPEC_compatible_dialect.md) the ring carries a user-chosen
# "_active" slot; the old first-present-wins order survives only as the
# back-compat path for rings that predate it (see active_brain()).
PROVIDER_SLOTS = tuple(r["slot"] for r in provider_table.PINNED) + provider_table.BODY_ONLY


def provider_slots(dotenv_path=None) -> tuple[str, ...]:
    """Every provider slot the body knows: the pinned table plus any
    Aedelsten-catalogued slot (docs/SPEC_provider_slots.md §3)."""
    return provider_table.slots(dotenv_path)

# Retired 2026-08-03 by doctrine: broker is the default at
# ALL times unless the user has specifically used the model picker. First-
# present-wins let an attached-but-never-chosen vendor silently steer the
# body — the exact mechanism that armed the terminal_auth loop of that day.
# Kept in git history for the ledger; do not restore. Broker default is a
# statement, not a fallback.
_LEGACY_ORDER = ()  # sealed empty — no legacy precedence, ever


# ── Crypto (the mind's recipe, the keyring's magic) ──────────────────────

def _derive_key(aedk: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt,
                info=_HKDF_INFO).derive(aedk.encode("utf-8"))


def seal_keyring(aedk: str, data: dict) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not aedk:
        raise ValueError("cannot seal the keyring without the Aedelgard key (aedk)")
    plaintext = json.dumps(data, indent=2).encode("utf-8")
    salt = os.urandom(_SALT_LEN)
    nonce = os.urandom(_NONCE_LEN)
    ct = AESGCM(_derive_key(aedk, salt)).encrypt(nonce, plaintext, MAGIC)
    return MAGIC + salt + nonce + ct


def unseal_keyring(aedk: str, blob: bytes) -> dict:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    head = len(MAGIC) + _SALT_LEN + _NONCE_LEN
    if len(blob) <= head or not blob.startswith(MAGIC):
        raise ValueError("not a sealed keyring (missing AEDKRNG1 header)")
    salt = blob[len(MAGIC):len(MAGIC) + _SALT_LEN]
    nonce = blob[len(MAGIC) + _SALT_LEN:head]
    try:
        plaintext = AESGCM(_derive_key(aedk, salt)).decrypt(
            nonce, blob[head:], MAGIC)
    except InvalidTag:
        raise ValueError("this Aedelgard key does not open this keyring")
    return json.loads(plaintext.decode("utf-8"))


# ── The local keyring file ───────────────────────────────────────────────

def keyring_path(dotenv_path: str | Path) -> Path:
    return Path(dotenv_path).resolve().parent / "keyring.enc"


def load(dotenv_path: str | Path, aedk: str) -> dict:
    p = keyring_path(dotenv_path)
    if not p.exists():
        return {}
    return unseal_keyring(aedk, p.read_bytes())


def save(dotenv_path: str | Path, aedk: str, data: dict) -> Path:
    p = keyring_path(dotenv_path)
    p.write_bytes(seal_keyring(aedk, data))
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass  # Windows: NTFS ACLs already scope to the user profile
    audit_save(dotenv_path, data)
    return p


# ── The audit trail (THE BRAIN STICKS, 2026-10-14) ───────────────────────
# Every successful ring save leaves ONE JSON line naming its writer and the
# chosen models — never a key, token or any other slot field. An audit
# failure must never raise, block or undo the save.

_AUDIT_NAME = "keyring-audit.jsonl"
_AUDIT_SKIP = {"keyring.py", "local_keyring.py"}


def _audit_caller() -> str:
    """The nearest up-to-4 frames OUTSIDE the keyring modules, nearest first."""
    names = []
    frame = sys._getframe(1)
    while frame is not None and len(names) < 4:
        if Path(frame.f_code.co_filename).name not in _AUDIT_SKIP:
            names.append(f"{frame.f_globals.get('__name__', '?')}:{frame.f_code.co_name}")
        frame = frame.f_back
    return " < ".join(names)


def audit_save(dotenv_path, data: dict) -> None:
    """Append one audit line next to the ring. Never raises."""
    try:
        models = {slot: entry["model"] for slot, entry in data.items()
                  if isinstance(entry, dict) and "model" in entry}
        record = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "caller": _audit_caller(),
            "active": data.get("_active"),
            "models": models,
        }
        path = Path(dotenv_path).resolve().parent / _AUDIT_NAME
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")
    except Exception:
        log.debug("keyring audit write failed", exc_info=True)


def set_key(data: dict, slot_id: str, key: str, **extras) -> dict:
    data = dict(data)
    data[slot_id] = {"key": key, "added_at": int(time.time())}
    return data


def remove_key(data: dict, slot_id: str) -> dict:
    data = dict(data)
    data.pop(slot_id, None)
    return data


def secret_defect(value: str) -> str | None:
    """THE CLEAN KEY (2026-07-12). A credential that could never be real:
    HTTP headers must be ASCII, so a key carrying a stray glyph (a masking
    character, a smart quote, a reflowed copy from a chat app) dies inside
    the HTTP client as a codec traceback instead of a sentence. A family
    body lost every turn to a single U+25B8 at position 42 of its stored
    Anthropic key. Catch it at every door. Returns a human reason, or None
    if the value is clean (empty values are the caller's concern)."""
    if not value:
        return None
    for i, ch in enumerate(value):
        if not (33 <= ord(ch) <= 126):
            return (f"it contains a character no real credential has "
                    f"(U+{ord(ch):04X} at position {i}) — likely a decorated "
                    f"or reflowed copy. Paste it fresh from the provider "
                    f"console.")
    return None


def masked(data: dict) -> dict:
    """Slot states safe to show a browser: presence + last 4, never the key.
    Meta entries (underscore-prefixed, e.g. "_active") are not slots."""
    out = {}
    for slot, rec in data.items():
        if slot.startswith("_") or not isinstance(rec, dict):
            continue
        if slot == "github" and "accounts" in rec:
            accounts = {}
            for acc, info in (rec.get("accounts") or {}).items():
                if not isinstance(info, dict):
                    continue
                token = info.get("token", "") or ""
                accounts[acc] = {
                    "tail": token[-4:] if len(token) >= 8 else "",
                    "user": info.get("user") or acc,
                    "host": info.get("host") or "github.com",
                    "scopes": info.get("scopes") or [],
                    "added_at": info.get("added_at"),
                }
            out[slot] = {
                "present": bool(rec.get("accounts")),
                "default": rec.get("default"),
                "accounts": accounts,
            }
            continue
        k = rec.get("key", "")
        out[slot] = {"present": bool(k or rec.get("base_url") or rec.get("model")),
                     "tail": k[-4:] if len(k) >= 8 else "",
                     "added_at": rec.get("added_at"),
                     "model": rec.get("model") or "",
                     "base_url": rec.get("base_url") or ""}
    return out


# ── Multi-account GitHub profiles ────────────────────────────────────────
# GitHub is a *capability*, not a thinking brain: the ring holds named
# accounts under data["github"] = {"default": <name>, "accounts": {...}}.
# Tokens never hydrate os.environ (capabilities.RESERVED includes "github")
# and are never written to .env; a bound repo mints an ephemeral GIT_ASKPASS
# instead (see harness/repos.py).


def _github_rec(data: dict) -> dict:
    rec = data.get("github")
    if not isinstance(rec, dict):
        rec = {}
    accounts = rec.get("accounts")
    if not isinstance(accounts, dict):
        accounts = {}
    return {"default": rec.get("default"), "accounts": accounts}


def set_github_account(data: dict, account: str, token: str, user: str = "",
                       host: str = "github.com", scopes=None) -> dict:
    """Store (or replace) a named GitHub account in the sealed ring."""
    data = dict(data)
    rec = _github_rec(data)
    accounts = dict(rec["accounts"])
    accounts[account] = {
        "token": token,
        "user": user or account,
        "host": host,
        "scopes": list(scopes or []),
        "added_at": int(time.time()),
    }
    default = rec.get("default")
    if default not in accounts:
        default = account
    data["github"] = {"default": default, "accounts": accounts}
    return data


def github_accounts(data: dict) -> dict:
    """``{"default": <name|None>, "accounts": {...}}`` — empty when none exist."""
    if not isinstance(data, dict):
        return {"default": None, "accounts": {}}
    rec = _github_rec(data)
    return {"default": rec.get("default"), "accounts": dict(rec["accounts"])}


def get_github_token(data: dict, account: str | None = None) -> str | None:
    """The token for ``account`` (or the ring's default when None), else None."""
    rec = github_accounts(data)
    name = account if account is not None else rec.get("default")
    if not name:
        return None
    info = rec["accounts"].get(name)
    if not isinstance(info, dict):
        return None
    return info.get("token")


def set_github_default(data: dict, account: str) -> dict:
    """Point the ring's default GitHub account at ``account``."""
    data = dict(data)
    rec = _github_rec(data)
    if account not in rec["accounts"]:
        raise ValueError(f"unknown GitHub account: {account!r}")
    data["github"] = {"default": account, "accounts": rec["accounts"]}
    return data


def remove_github_account(data: dict, account: str) -> dict:
    """Drop ``account``; if it was default, fall to the first remaining one."""
    data = dict(data)
    rec = _github_rec(data)
    accounts = dict(rec["accounts"])
    accounts.pop(account, None)
    default = rec.get("default")
    if default == account or default not in accounts:
        default = next(iter(accounts), None)
    data["github"] = {"default": default, "accounts": accounts}
    return data


BRAIN_KEY_VARS = {"anthropic": "ANTHROPIC_API_KEY",
                  "gemini": "GEMINI_API_KEY",
                  "openai": "OPENAI_API_KEY",
                  "aedelgard": "AEDELGARD_AEDK"}

# Wave 6 F5 — ROLE-SCOPED ORGAN KEY. `OPENAI_API_KEY` is the THINKING variable:
# an active custom/local brain owns it, so the body's real OpenAI key would be
# shadowed for every ability that reads the environment (image gen, the
# council). The organ keeps its own name so both truths can coexist.
OPENAI_ORGAN_VAR = "OPENAI_ORGAN_API_KEY"

# Wave 6 F5 — THE VAULT KEY IS MEMORY, NEVER DISK. `AEDELGARD_VAULT_KEY` seals
# the mind at rest; it is exported into the PROCESS environment at hydration and
# must never be written to `.env` (a plaintext vault key is the vault open).
VAULT_KEY_VAR = "AEDELGARD_VAULT_KEY"

# One broker default for the whole body (was copy-pasted across six sites).
BROKER_DEFAULT = "https://hq.aedelgard.com"


def vault_key_of(data: dict) -> str | None:
    """The ring's vault key (``data["vault_key"]``), or None when absent.

    Accepts either the ring's ``{"key": ...}`` record shape or a bare string so
    a hand-written ring cannot silently lose its vault key."""
    rec = data.get("vault_key") if isinstance(data, dict) else None
    if isinstance(rec, dict):
        rec = rec.get("key")
    value = rec.strip() if isinstance(rec, str) else ""
    return value or None


def seed_aedk(dotenv_path, environ=None) -> str:
    """Put the ring's aedk into the environment BEFORE anyone asks for it.

    Boot order matters (sealed 2026-11-07): pending restore, channel migration
    and hydration all read ``os.environ["AEDELGARD_AEDK"]``, yet the ring's
    copy is exported only by :func:`hydrate_process_env` — which runs last.
    Idempotent, never raises, returns the aedk now in play (possibly "").
    """
    if environ is None:
        environ = os.environ
    if (environ.get("AEDELGARD_AEDK") or "").strip():
        return environ["AEDELGARD_AEDK"].strip()
    try:
        from harness import local_keyring as lk
        if dotenv_path and lk.exists(dotenv_path):
            rec = lk.load(dotenv_path).get("aedelgard")
            if isinstance(rec, dict) and (rec.get("key") or "").strip():
                environ["AEDELGARD_AEDK"] = rec["key"].strip()
    except (ValueError, OSError):
        pass
    return (environ.get("AEDELGARD_AEDK") or "").strip()


def aedk_and_broker(dotenv_path=None, environ=None) -> tuple[str, str]:
    """Resolve ``(aedk, broker_url)`` — the ring is the source, the file the way back.

    Precedence: an explicit process value is never second-guessed; then the
    sealed ring; then the plaintext .env, which a body mid-migration still
    boots from. Never raises — a body with no aedk has none and says so with
    an empty string. The broker always resolves to at least BROKER_DEFAULT.
    """
    if environ is None:
        environ = os.environ
    aedk = (environ.get("AEDELGARD_AEDK") or "").strip()
    broker = (environ.get("AEDELGARD_BROKER_URL") or "").strip()
    if not aedk:
        try:
            from harness import local_keyring as lk
            if dotenv_path and lk.exists(dotenv_path):
                rec = lk.load(dotenv_path).get("aedelgard")
                if isinstance(rec, dict):
                    aedk = (rec.get("key") or "").strip()
        except (ValueError, OSError):
            pass
    if dotenv_path:
        if not aedk:
            aedk = (env_get(dotenv_path, "AEDELGARD_AEDK") or "").strip()
        if not broker:
            broker = (env_get(dotenv_path, "AEDELGARD_BROKER_URL") or "").strip()
    return aedk, broker or BROKER_DEFAULT


def env_carries(dotenv_path, name: str, value: str) -> bool:
    """Verify by substance (v0.19.5 THE TRIAGE): did a credential actually
    land in the runtime config? Re-reads the file — never trusts the writer's
    word for it."""
    try:
        text = Path(dotenv_path).read_text(encoding="utf-8")
    except OSError:
        return False
    return f"{name}={value}" in text


def env_get(dotenv_path, name: str) -> str | None:
    """Read one variable from the body's runtime config FILE. The file, not
    the process environment, is what a relaunch will boot from — so any
    decision about what the NEXT process will run must read here. The
    process env is a surrogate that drifts (a test runner, a parent shell, a
    setup change not yet relaunched). Returns None when absent/unreadable."""
    try:
        text = Path(dotenv_path).read_text(encoding="utf-8")
    except OSError:
        return None
    val = None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip() == name:
            val = v.strip().strip('"').strip("'")
    return val


def slot_attached(data: dict, slot: str) -> bool:
    """Is this provider slot usable as a brain? A key for the keyed slots;
    an endpoint(+model) for the keyless local slot."""
    rec = data.get(slot) or {}
    if not isinstance(rec, dict):
        return False
    if slot == "local":
        return bool(rec.get("model") or rec.get("base_url"))
    if slot in provider_table.GROUND:
        return bool(rec.get("model"))
    return bool(rec.get("key"))


def active_brain(data: dict) -> str | None:
    """Which attached slot carries the thinking.

    THE BROKER IS THE ANCHOR (sealed 2026-08-03, following
    the terminal_auth-loop scar of that day): the Aedelgard broker is the
    default at ALL times, in ALL rings, unless the user has SPECIFICALLY
    used the model picker to name a direct-vendor brain — which persists as
    `_active` in this ring. Attachments (`/keys`) do NOT vote; only the
    picker's explicit choice, or an explicit "set active" on /keys, does.

    Returns:
      - the named slot when `_active` names an attached provider slot
      - None (= broker) in every other case: unset, cleared, or explicit
        "aedelgard"

    The old first-present-wins fallback is retired. Rings that predate
    `_active` land on the broker — which is the correct anchor whether or
    not they had an anthropic attachment sitting there from an old session.
    """
    chosen = data.get("_active")
    if isinstance(chosen, str) and (chosen in provider_slots()
                                    or chosen in provider_table.GROUND) and \
            slot_attached(data, chosen):
        return chosen
    return None  # broker


def set_active(data: dict, slot: str | None) -> dict:
    """Choose the brain. None/"" = clear the choice (relay unless legacy
    attachments exist)."""
    data = dict(data)
    if slot:
        data["_active"] = slot
    else:
        data.pop("_active", None)
    return data


# ── The manifest (the published catalogue) ───────────────────────────────

_FALLBACK_MANIFEST = {
    "manifest_version": 0,
    "doctrine": "The Aedelgard key is the door. Everything below attaches "
                "beneath your key and never replaces it.",
    "provider_keys": [
        {"id": "anthropic", "label": "Anthropic (Claude)", "prefix": "sk-ant-",
         "unlocks": "Direct thinking on your own Claude key — operator-blind "
                    "by construction on this body.", "status": "live",
         "cost_note": "Billed by Anthropic on your key, per token."},
        {"id": "gemini", "label": "Google (Gemini)", "prefix": "AIza",
         "unlocks": "Direct thinking on your own Gemini key.", "status": "live",
         "cost_note": "Billed by Google on your key, per token."},
        {"id": "openai", "label": "OpenAI (GPT)", "prefix": "sk-",
         "unlocks": "Direct thinking on your own OpenAI key.", "status": "live",
         "kind": "provider", "fields": ["key", "model"],
         "cost_note": "Billed by OpenAI on your key, per token."},
        {"id": "mistral", "label": "Mistral (EU)", "prefix": "",
         "unlocks": "Direct thinking on your own Mistral key, EU-hosted.", "status": "live",
         "kind": "provider", "fields": ["key", "model"],
         "cost_note": "Billed by Mistral on your key, per token."},
        {"id": "berget", "label": "Berget AI (Sweden, EU)", "prefix": "",
         "unlocks": "Direct thinking on your own Berget key, hosted in Sweden.", "status": "live",
         "kind": "provider", "fields": ["key", "model"],
         "cost_note": "Billed by Berget on your key, per token (EUR)."},
        {"id": "local", "label": "Local model (Ollama / LM Studio / vLLM)",
         "prefix": "", "kind": "endpoint", "fields": ["base_url", "model"],
         "unlocks": "Thinking on your own hardware — offline-capable, no "
                    "per-token rent, prompts never leave the machine.",
         "status": "live", "cost_note": "Free — your own compute."},
        {"id": "custom", "label": "Custom endpoint (OpenAI-compatible)",
         "prefix": "", "kind": "endpoint+key",
         "fields": ["base_url", "key", "model"],
         "unlocks": "Any /chat/completions endpoint: OpenRouter, DeepSeek, "
                    "Groq, xAI, Mistral, your own server.",
         "status": "live", "cost_note": "Billed by that provider on your key."},
    ],
    "capability_keys": [],
    "comms_keys": [
        {"id": "discord", "label": "Discord Bot Token", "prefix": "",
         "unlocks": "Direct Discord communications — your companion joins your server or DMs.",
         "status": "live", "cost_note": "Free — connects to your Discord Application."},
    ],
}


def complete_manifest(m: dict, dotenv_path=None) -> dict:
    """A copy of ``m`` whose ``provider_keys`` gains one live entry per provider
    slot it lacks. Existing entries are untouched; the input is never mutated."""
    out = copy.deepcopy(m)
    keys = out.get("provider_keys")
    if not isinstance(keys, list):
        keys = []
        out["provider_keys"] = keys
    have = {c.get("id") for c in keys if isinstance(c, dict)}
    for slot in provider_slots(dotenv_path):
        if slot in provider_table.BODY_ONLY or slot in have:
            continue
        row = provider_table.row(slot, dotenv_path) or {}
        label = row.get("label") or slot
        prefix = row.get("key_prefix") or ()
        keys.append({
            "id": slot,
            "label": label,
            "prefix": prefix[0] if prefix else "",
            "unlocks": f"Direct thinking on your own {label} key.",
            "status": "live",
            "cost_note": f"Billed by {label} on your key, per token.",
        })
    return out


def fetch_manifest(broker_url: str, dotenv_path: str | Path | None = None) -> dict:
    """The broker's published catalogue, cached beside the .env so the /keys
    page renders offline. Falls back to the built-in minimum."""
    cache = (Path(dotenv_path).resolve().parent / "capability_manifest.cache.json"
             if dotenv_path else None)
    try:
        import httpx
        r = httpx.get(f"{broker_url.rstrip('/')}/v1/manifest/capabilities",
                      timeout=8.0)
        if r.status_code == 200:
            m = r.json()
            if cache:
                try:
                    cache.write_text(json.dumps(m, indent=2), encoding="utf-8")
                except OSError:
                    pass
            return complete_manifest(m, dotenv_path)
    except Exception:
        pass
    if cache and cache.exists():
        try:
            return complete_manifest(json.loads(cache.read_text(encoding="utf-8")), dotenv_path)
        except (OSError, json.JSONDecodeError):
            pass
    return complete_manifest(dict(_FALLBACK_MANIFEST), dotenv_path)


# ── Applying attachments: who carries the thinking ───────────────────────



# ── Process environment hydration (Keyring-First architecture) ───────────

def hydrate_process_env(data: dict, env_dict=None) -> None:
    """Hydrate process environment variables in-memory from the sealed keyring.
    Ensures that active thinking keys, capability organs, and comms tokens are
    available in os.environ without needing plaintext disk storage in .env."""
    if env_dict is None:
        env_dict = os.environ

    # 1. Thinking brain
    slot = active_brain(data)
    if slot:
        env_dict["AGENT_PROVIDER"] = slot
        rec = data.get(slot) or {}
        if slot == "local":
            if rec.get("base_url"): env_dict["OPENAI_BASE_URL"] = rec["base_url"]
            if rec.get("model"):
                env_dict["OPENAI_MODEL"] = rec["model"]
                env_dict["AGENT_MODEL"] = rec["model"]
        elif slot == "custom":
            if rec.get("key"): env_dict["OPENAI_API_KEY"] = rec["key"]
            if rec.get("base_url"): env_dict["OPENAI_BASE_URL"] = rec["base_url"]
            if rec.get("model"):
                env_dict["OPENAI_MODEL"] = rec["model"]
                env_dict["AGENT_MODEL"] = rec["model"]
        else:
            key_var, model_var, base_var = provider_table.env_names(slot)
            if rec.get("key"): env_dict[key_var] = rec["key"]
            if rec.get("model"):
                env_dict[model_var] = rec["model"]
                env_dict["AGENT_MODEL"] = rec["model"]
            if rec.get("base_url"): env_dict[base_var] = rec["base_url"]
            if slot == "bedrock" and rec.get("region"):
                env_dict["AWS_REGION"] = rec["region"]

        # 1b. Fallback ladder — exported for the fallback provider chain.
        # A local brain never falls back to the cloud, not even on a chain
        # stored while another brain was active (fallback_ladder.derive).
        if slot == "local":
            env_dict["AGENT_MODEL_FALLBACKS"] = ""
        elif isinstance(data.get("_model_fallbacks"), str) and data["_model_fallbacks"]:
            env_dict["AGENT_MODEL_FALLBACKS"] = data["_model_fallbacks"]
        elif not env_dict.get("AGENT_MODEL_FALLBACKS"):
            derived = fallback_ladder.derive(data, slot)
            if derived:
                env_dict["AGENT_MODEL_FALLBACKS"] = derived
    else:
        env_dict["AGENT_PROVIDER"] = "aedelgard"

    # 2. Organs & Capabilities (always available regardless of active thinking brain)
    # Every held provider key on the ring powers the abilities that read os.environ
    # (image gen, council, etc.), without overriding the active brain or a pre-existing env.
    for slot in provider_slots():
        if slot in ("local", "custom"):
            continue
        rec = data.get(slot)
        key_var, _model_var, _base_var = provider_table.env_names(slot)
        if isinstance(rec, dict) and rec.get("key") and key_var not in env_dict:
            env_dict[key_var] = rec["key"]

    # 2b. F5 role-scoped organ key (Wave 6). When an active custom/local brain
    # owns OPENAI_API_KEY, the held OpenAI key is still the body's IMAGE GEN /
    # COUNCIL credential — export it under its own name so the organ keeps
    # working without ever fighting the brain for the thinking variable.
    rec_openai = data.get("openai")
    if (isinstance(rec_openai, dict) and rec_openai.get("key")
            and not env_dict.get(OPENAI_ORGAN_VAR)):
        env_dict[OPENAI_ORGAN_VAR] = rec_openai["key"]

    # 2c. F5 in-memory-only vault key (Wave 6). Hydrated into the process env,
    # never into .env: the vault key seals the mind at rest and a copy on disk
    # would be the vault standing open.
    _vault = vault_key_of(data)
    if _vault and not env_dict.get(VAULT_KEY_VAR):
        env_dict[VAULT_KEY_VAR] = _vault

    if "elevenlabs" in data and data["elevenlabs"].get("key"):
        env_dict["ELEVENLABS_API_KEY"] = data["elevenlabs"]["key"]
    if "firecrawl" in data and data["firecrawl"].get("key"):
        env_dict["FIRECRAWL_API_KEY"] = data["firecrawl"]["key"]
    if "tavily" in data and data["tavily"].get("key"):
        env_dict["TAVILY_API_KEY"] = data["tavily"]["key"]

    # Generic capability slots (§13.4): every non-reserved ring entry with a key
    # is exported under AEDELGARD_KEY_<SLOT>.
    # The aedk is a BRAIN key, not a capability key (sealed 2026-11-07). Every
    # consumer — broker relay, mind sync, boot safety net, channel migration,
    # pending restore, Tower — reads AEDELGARD_AEDK. The generic loop below
    # would export the ring's `aedelgard` slot only as AEDELGARD_KEY_AEDELGARD
    # (is_reserved("aedelgard") is False: it is not a pinned provider slot),
    # which NOTHING reads. That mismatch is why the aedk lived in plaintext
    # .env and why deleting that line took the broker relay dark in silence.
    aedk_var = BRAIN_KEY_VARS["aedelgard"]
    _aed_rec = data.get("aedelgard")
    if (isinstance(_aed_rec, dict) and _aed_rec.get("key")
            and not env_dict.get(aedk_var)):
        env_dict[aedk_var] = _aed_rec["key"]

    from harness import capabilities
    # The vault key is not a capability either: it is exported once, above,
    # under its own name — never as AEDELGARD_KEY_VAULT_KEY.
    env_dict.update(capabilities.ring_env(
        {k: v for k, v in data.items() if k != "vault_key"}))

def brain_env_lines(data: dict, aedk: str, broker_url: str) -> list[str]:
    """Compute the .env brain lines from the keyring. The aedk lines are
    ALWAYS present (the root persists across every attachment change —
    vault, sync and identity continuity never break). A provider attachment,
    when present, carries the thinking; otherwise the aedk relay does.

    THE VAULT KEY IS NEVER WRITTEN HERE (Wave 6 F5): ``AEDELGARD_VAULT_KEY``
    is hydrated into the process environment only. Nothing in this function
    may ever emit it — a plaintext vault key on disk is the vault open."""
    lines = [f"AEDELGARD_BROKER_URL={broker_url}",
             f"AEDELGARD_AEDK={aedk}"]
    slot = active_brain(data)
    rec = data.get(slot) or {} if slot else {}
    if slot == "local":
        head = ["AGENT_PROVIDER=local"]
        if rec.get("base_url"):
            head.append(f"OPENAI_BASE_URL={rec['base_url']}")
        if rec.get("model"):
            head.append(f"OPENAI_MODEL={rec['model']}")
        lines = head + lines
    elif slot == "custom":
        head = ["AGENT_PROVIDER=custom",
                f"OPENAI_API_KEY={rec.get('key', '')}",
                f"OPENAI_BASE_URL={rec.get('base_url', '')}"]
        if rec.get("model"):
            head.append(f"OPENAI_MODEL={rec['model']}")
        lines = head + lines
    elif slot:
        key_var, model_var, base_var = provider_table.env_names(slot)
        head = [f"AGENT_PROVIDER={slot}", f"{key_var}={rec.get('key', '')}"]
        if slot == "gemini":
            head.append("GEMINI_MODEL=" + rec.get("model", "gemini-2.5-flash"))
        elif rec.get("model"):
            head.append(f"{model_var}={rec['model']}")
        if rec.get("base_url"):
            head.append(f"{base_var}={rec['base_url']}")
        lines = head + lines
    else:
        lines = ["AGENT_PROVIDER=aedelgard"] + lines

    # Organs & capabilities: only the OpenAI organ is written to disk.
    if slot != "openai":
        rec_o = data.get("openai")
        if isinstance(rec_o, dict) and rec_o.get("key"):
            lines.append(f"OPENAI_API_KEY={rec_o['key']}")
    if "elevenlabs" in data and data["elevenlabs"].get("key"):
        lines.append(f"ELEVENLABS_API_KEY={data['elevenlabs']['key']}")
    if "firecrawl" in data and data["firecrawl"].get("key"):
        lines.append(f"FIRECRAWL_API_KEY={data['firecrawl']['key']}")
    if "tavily" in data and data["tavily"].get("key"):
        lines.append(f"TAVILY_API_KEY={data['tavily']['key']}")
    return lines


def write_private(path: str | Path, text: str) -> None:
    """Write text (utf-8) so the file is owner-only (0600)."""
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)


def brain_env_names(dotenv_path=None) -> set:
    """Every variable :func:`rewrite_env` owns and may therefore strip.

    DERIVED FROM THE TABLE, NEVER HAND-LISTED (Wave 6 F5): a body that
    switches away from a provider must not keep that provider's stale
    ``*_API_KEY`` / ``*_MODEL`` / ``*_BASE_URL`` lines, including slots only
    Aedelsten's catalogue knows about. Growing the table therefore grows the
    strip list for free.
    """
    # AGENT_MODEL is deliberately NOT here: on a broker-anchored body it is
    # the keeper's picker override, not a mirror of any slot's model.
    keys = {"AGENT_PROVIDER",
            "OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL",
            OPENAI_ORGAN_VAR,
            "ELEVENLABS_API_KEY", "FIRECRAWL_API_KEY", "TAVILY_API_KEY",
            "DISCORD_BOT_TOKEN", "AEDELGARD_BROKER_URL", "AEDELGARD_AEDK",
            VAULT_KEY_VAR}
    for slot in provider_slots(dotenv_path):
        keys.update(provider_table.env_names(slot))
    return keys


def rewrite_env(dotenv_path: str | Path, data: dict, aedk: str,
                broker_url: str) -> None:
    """Rewrite the .env brain section, preserving non-brain lines verbatim."""
    brain_keys = brain_env_names(dotenv_path)
    p = Path(dotenv_path)
    kept = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            name = line.split("=", 1)[0].strip()
            if name in brain_keys:
                continue
            kept.append(line)
    if not kept:
        kept = ["# Written by the Aedelgard body first-run setup.",
                "TOWER_HOST=127.0.0.1", "TOWER_PORT=8080"]
    write_private(p, "\n".join(kept + brain_env_lines(data, aedk, broker_url))
                  + "\n")


# ── The courier: blind sync of the sealed keyring ────────────────────────

class KeyringSyncClient:
    """Rides the same device-token session as the mind courier; ships only
    AEDKRNG1 ciphertext to /v1/sync/keyring. Best-effort by design — a body
    that cannot reach the broker still has its local keyring."""

    def __init__(self, *, broker_url: str | None = None,
                 aedk: str | None = None, vault_key: str | None = None):
        from harness.mind_sync import MindSyncClient
        self._c = MindSyncClient(broker_url=broker_url, aedk=aedk)
        # B1-sibling (Wave 6): the registration key (aedk) authenticates to the
        # broker; the VAULT KEY seals what travels. They are two different
        # secrets — the broker must never be able to open what it stores.
        self.aedk = self._c.aedk
        self.vault_key = (vault_key or os.environ.get(VAULT_KEY_VAR) or "").strip() or None
        self._seal_secret = self.vault_key or self.aedk

    def _push_blob(self, dotenv_path: str | Path) -> bytes:
        """The bytes to ship: the local ring, re-sealed under the vault key when
        that differs from the aedk it is stored under on this device."""
        p = keyring_path(dotenv_path)
        if not p.exists():
            raise RuntimeError("no local keyring to push")
        blob = p.read_bytes()
        if self._seal_secret == self.aedk:
            return blob
        try:
            data = unseal_keyring(self.aedk, blob)
        except ValueError:
            return blob  # not sealed under our aedk — ship it untouched
        return seal_keyring(self._seal_secret, data)

    def _unseal_any(self, blob: bytes) -> dict:
        """Open a pulled blob: the vault key first, then the aedk fallback
        (rings pushed before the vault-key split are sealed under the aedk).
        Raises when neither secret opens it — a blob we cannot open is not
        adopted."""
        last = ValueError("no seal secret available to open this keyring")
        for secret in (self.vault_key, self.aedk):
            if not secret:
                continue
            try:
                return unseal_keyring(secret, blob)
            except ValueError as exc:
                last = exc
        raise last

    def push(self, dotenv_path: str | Path) -> dict:
        import hashlib
        blob = self._push_blob(dotenv_path)
        r = self._c._request("POST", "/v1/sync/keyring", content=blob,
                             headers={"X-Keyring-SHA256":
                                      hashlib.sha256(blob).hexdigest()})
        if r.status_code != 200:
            raise RuntimeError(f"keyring push HTTP {r.status_code}: {r.text[:160]}")
        return r.json()

    def pull(self, dotenv_path: str | Path) -> dict:
        """Fetch the sealed keyring and lay it down locally. Verifies it opens
        with OUR vault key (aedk fallback) before writing."""
        r = self._c._request("GET", "/v1/sync/keyring")
        if r.status_code == 404:
            return {"restored": False, "reason": "vault keyring is empty"}
        if r.status_code != 200:
            raise RuntimeError(f"keyring pull HTTP {r.status_code}: {r.text[:160]}")
        self._unseal_any(r.content)  # raises if wrong key/corrupt
        p = keyring_path(dotenv_path)
        p.write_bytes(r.content)
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
        return {"restored": True, "sealed_bytes": len(r.content)}

    def meta(self) -> dict:
        r = self._c._request("GET", "/v1/sync/keyring/meta")
        if r.status_code != 200:
            raise RuntimeError(f"keyring meta HTTP {r.status_code}: {r.text[:160]}")
        return r.json()
