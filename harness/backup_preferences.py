"""Local, deterministic preferences for optional backup education.

No timers, analytics, network calls or model invocations. UI integration must
call acknowledge only after rendering an invitation. Unknown/damaged state
fails quiet: losing a preference file's validity is not permission to advertise.
"""
import json
import os
from pathlib import Path
import tempfile

NAME = 'backup_preferences.json'
MODES = {'undecided', 'self_managed', 'cloud', 'dismissed'}


def load(root):
    path = Path(root) / NAME
    if not path.exists():
        return {'mode': 'undecided', 'invitation_seen': False, 'reminders_opt_in': False}
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if state.get('mode') not in MODES:
            raise ValueError('unknown mode')
        if any(type(state.get(k)) is not bool for k in ('invitation_seen', 'reminders_opt_in')):
            raise ValueError('invalid preference')
        return state
    except (ValueError, OSError, AttributeError):
        return {'mode': 'dismissed', 'invitation_seen': True, 'reminders_opt_in': False}


def save(root, *, mode, reminders_opt_in=False, invitation_seen=True):
    if mode not in MODES:
        raise ValueError('Unknown backup preference')
    if type(reminders_opt_in) is not bool or type(invitation_seen) is not bool:
        raise ValueError('Preferences must use explicit boolean values')
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    state = {'mode': mode, 'reminders_opt_in': reminders_opt_in,
             'invitation_seen': invitation_seen}
    fd, name = tempfile.mkstemp(prefix='.backup-preferences-', dir=root)
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(state, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, root / NAME)
    finally:
        if os.path.exists(name):
            os.unlink(name)
    return state


def invitation_due(root, *, meaningful_use=False, task_in_progress=False):
    """At most one acquisition invitation; reminder consent never re-enables it.

    Caller supplies meaningful_use from existing local activity, not content
    inspection. No fixed day/count threshold pretends to measure value here.
    """
    state = load(root)
    return bool(meaningful_use and not task_in_progress
                and state['mode'] == 'undecided' and not state['invitation_seen'])
