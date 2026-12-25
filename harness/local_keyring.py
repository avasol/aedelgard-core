"""Device-local keyring, independent of cloud subscription credentials.

This store is deliberately separate from the legacy cloud-key-sealed ring.
The wrapping secret is protected by filesystem permissions, not against a
process running as the same user. Neither file belongs in memory exports.
Migration is explicit and non-destructive; failed authentication never creates
an empty replacement ring.
"""
from pathlib import Path
import logging
import os
import secrets
import tempfile

from harness.keyring import seal_keyring, unseal_keyring, audit_save

log = logging.getLogger("aedelgard.keyring")

SECRET_NAME = '.local-keyring-secret'
RING_NAME = 'local-keyring.enc'


def _secret(root: Path, *, create: bool) -> str:
    path = root / SECRET_NAME
    try:
        value = path.read_text(encoding='ascii').strip()
    except FileNotFoundError:
        if not create:
            raise ValueError('Local keyring secret is missing; restore it before continuing')
        root.mkdir(parents=True, exist_ok=True)
        value = secrets.token_hex(32)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return _secret(root, create=False)
        with os.fdopen(fd, 'w', encoding='ascii') as f:
            f.write(value)
            f.flush()
            os.fsync(f.fileno())
    if len(value) != 64 or any(c not in '0123456789abcdef' for c in value):
        raise ValueError('Local keyring secret is invalid')
    return value


def load(dotenv_path) -> dict:
    root = Path(dotenv_path).resolve().parent
    path = root / RING_NAME
    if not path.exists():
        return {}
    return unseal_keyring(_secret(root, create=False), path.read_bytes())


def save(dotenv_path, data: dict) -> Path:
    root = Path(dotenv_path).resolve().parent
    path = root / RING_NAME
    secret = _secret(root, create=not path.exists())
    if path.exists():
        unseal_keyring(secret, path.read_bytes())
    blob = seal_keyring(secret, data)
    # Verify before replacement. Atomic rename preserves the old ring on error.
    unseal_keyring(secret, blob)
    fd, name = tempfile.mkstemp(prefix='.local-keyring-', dir=root)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)
    audit_save(dotenv_path, data)
    return path


def migrate_legacy(dotenv_path, cloud_key: str) -> dict:
    """Explicit migration; preserve legacy bytes and refuse to overwrite local data."""
    from harness import keyring
    root = Path(dotenv_path).resolve().parent
    if (root / RING_NAME).exists():
        raise ValueError('Local keyring already exists; explicit reconciliation required')
    legacy = keyring.keyring_path(dotenv_path)
    if not legacy.exists():
        raise ValueError('No legacy keyring to migrate')
    data = keyring.load(dotenv_path, cloud_key)
    save(dotenv_path, data)
    return data


def configured(dotenv_path) -> bool:
    """Readiness is a decryptable active provider, never just a marker file."""
    from harness.keyring import active_brain, PROVIDER_SLOTS, slot_attached
    data = load(dotenv_path)
    slot = active_brain(data)
    return slot in PROVIDER_SLOTS and slot_attached(data, slot)


def _mirror_keys(dotenv_path) -> set[str]:
    """Every name `brain_env_lines` can write as a MIRROR of a ring fact.

    THE FILE IS NOT THE MIRROR (sealed 2026-11-07): the ring answers the
    provider and the model at every boot (`hydrate_startup`), so a copy on
    disk can only ever DISAGREE with the authority — and each disagreement
    arrived as a boot warning the keeper could do nothing about. Derived from
    the slot table rather than hand-listed so it cannot drift.
    """
    from harness.keyring import provider_slots
    from harness import provider_table
    keys = {'AGENT_PROVIDER', 'AGENT_MODEL'}
    for slot in provider_slots(dotenv_path):
        _key_var, model_var, base_var = provider_table.env_names(slot)
        keys.add(model_var)
        keys.add(base_var)
    return keys


def write_config(dotenv_path, data: dict) -> None:
    """Strip the brain mirrors; keep the keeper's overrides and the way back.

    What remains in `.env` is what a file is good at:
      · overrides (TOWER_*, AEDELGARD_MORNING_TIME, _HERALD_TEXT, _MODE, …)
      · AEDELGARD_AEDK + AEDELGARD_BROKER_URL — the root and the road back
        to the sealed ring (a body mid-migration still boots from it)
    The provider/model selection is NOT persisted: the ring is the source.
    Plaintext provider credentials are still refused outright.
    """
    p = Path(dotenv_path)
    # No provider secrets, cloud credentials or retired relay configuration.
    replaced = _mirror_keys(dotenv_path) | {
        'ANTHROPIC_API_KEY', 'GEMINI_API_KEY', 'OPENAI_API_KEY',
        'ELEVENLABS_API_KEY', 'FIRECRAWL_API_KEY', 'TAVILY_API_KEY'}
    kept = [line for line in p.read_text(encoding="utf-8").splitlines()
            if line.split('=', 1)[0].strip() not in replaced] if p.exists() else [
                'TOWER_HOST=127.0.0.1', 'TOWER_PORT=8080']
    p.write_text('\n'.join(kept) + '\n', encoding='utf-8')
    os.chmod(p, 0o600)


def hydrate_startup(dotenv_path, env) -> bool:
    """Load a local installation, failing closed on damage or no active model.

    Returns False only when this is not a local-keyring installation. An
    inherited credential cannot turn an empty/damaged local ring into a ready
    agent. Cloud-connected legacy stores remain outside this function.
    """
    root = Path(dotenv_path).resolve().parent
    if not (root / RING_NAME).exists() and not (root / SECRET_NAME).exists():
        return False
    from harness.keyring import hydrate_process_env, active_brain, env_get
    for name in ('ANTHROPIC_API_KEY', 'GEMINI_API_KEY', 'OPENAI_API_KEY'):
        env.pop(name, None)
    # A copy of the brain in the process environment is the same contamination
    # as one on disk: pop it before the ring speaks, so a slot with no model
    # leaves nothing behind to inherit.
    inherited_model = env.pop('AGENT_MODEL', None)
    env['AGENT_PROVIDER'] = 'unconfigured'
    try:
        data = load(dotenv_path)
        if active_brain(data):
            hydrate_process_env(data, env)
            slot = active_brain(data)
            ring_model = data.get(slot, {}).get("model")
            if inherited_model and inherited_model.strip() \
                    and inherited_model.strip() != ring_model:
                log.warning(
                    "AGENT_MODEL inherited from the environment: %r; the ring "
                    "says %r. The ring wins at boot", inherited_model, ring_model)
            dotenv_provider = env_get(dotenv_path, "AGENT_PROVIDER")
            if dotenv_provider and dotenv_provider.strip().lower() != slot.strip().lower():
                log.warning(
                    "AGENT_PROVIDER divergence: .env says %r but the keyring "
                    "says %r; the ring wins at boot", dotenv_provider, slot)
            selected = data.get(slot, {}).get("model")
            if selected:
                env["AGENT_MODEL"] = selected
                dotenv_model = env_get(dotenv_path, "AGENT_MODEL")
                if dotenv_model and dotenv_model != selected:
                    log.warning(
                        "AGENT_MODEL divergence: .env says %r but the keyring "
                        "says %r; the ring wins at boot", dotenv_model, selected)
            # The ladder is armed by its VALUE, not by the key's presence. A
            # hand-set (non-empty) chain is never overridden; an absent key or a
            # stranded "" is derived from the ring. "" is the fingerprint of the
            # old bug — _switch_model wrote it on every switch, and nothing else
            # in the product ever writes this key — so honouring it verbatim
            # would leave the ladder empty exactly where it is needed most.
            from harness import fallback_ladder
            _ladder = data.get("_model_fallbacks")
            if isinstance(_ladder, str) and _ladder and slot != "local":
                env["AGENT_MODEL_FALLBACKS"] = _ladder
            else:
                env["AGENT_MODEL_FALLBACKS"] = fallback_ladder.derive(data, slot)
    except (ValueError, OSError):
        # The setup/key UI reports the storage error without resetting it.
        pass
    return True


def exists(dotenv_path) -> bool:
    """A damaged local installation still owns its storage selection."""
    root = Path(dotenv_path).resolve().parent
    return (root / RING_NAME).exists() or (root / SECRET_NAME).exists()
