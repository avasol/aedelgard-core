"""Attach cloud authentication without moving memory or changing provider keys.

Ordering is deliberate: durable sync-off state before credentials become visible.
A crash may leave sync disabled, never enabled with an unconfirmed destination.
"""
import os
from pathlib import Path
import tempfile
import threading

_LOCK = threading.Lock()
BROKER = 'https://hq.aedelgard.com'


def _atomic_write(path, text):
    path = Path(path)
    fd, name = tempfile.mkstemp(prefix='.cloud-connect-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def connect(dotenv_path, key, *, env=None):
    """Caller validates cloud key and obtains explicit consent first.

    No network here; no overwrite of a previously connected cloud identity.
    Existing same-key calls are idempotent and do not disable later user opt-in.
    """
    from harness import local_keyring as lk, mind_sync as ms
    from harness.keyring import secret_defect
    import json
    if not isinstance(key, str) or not key.startswith(('aedk_', 'aedkp_', 'grk_')) or secret_defect(key):
        raise ValueError('Invalid cloud credential format')
    env = os.environ if env is None else env
    path = Path(dotenv_path).resolve()
    with _LOCK:
        if not lk.configured(path):
            raise ValueError('A configured local provider is required')
        text = path.read_text(encoding='utf-8')
        pairs = dict(line.split('=', 1) for line in text.splitlines() if '=' in line and not line.lstrip().startswith('#'))
        old = pairs.get('AEDELGARD_AEDK', '').strip() or env.get('AEDELGARD_AEDK', '').strip()
        if old:
            if old != key:
                raise ValueError('A different cloud key is already connected; no changes made')
            return {'connected': True, 'already_connected': True, 'memory_transferred': False}
        state = ms.load_sync_state(path.parent)
        state['continuous'] = False
        _atomic_write(path.parent / 'sync_state.json', json.dumps(state))
        kept = [line for line in text.splitlines() if line.split('=', 1)[0].strip() not in {'AEDELGARD_AEDK', 'AEDELGARD_BROKER_URL'}]
        _atomic_write(path, '\n'.join(kept + [f'AEDELGARD_AEDK={key}', f'AEDELGARD_BROKER_URL={BROKER}']) + '\n')
        env['AEDELGARD_AEDK'] = key
        env['AEDELGARD_BROKER_URL'] = BROKER
        return {'connected': True, 'already_connected': False,
                'continuous': False, 'memory_transferred': False}
