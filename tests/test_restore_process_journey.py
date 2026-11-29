"""Real encrypted export/restart/crash recovery. Synthetic roots only; no model calls.

This verifies storage continuity, NOT model judgment or semantic recall.
"""
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from harness import mind_sync as ms, pending_restore as pr

REPO = Path(__file__).resolve().parents[1]
KEY = 'synthetic-journey-key'


def child(root, code):
    # Do not inherit provider credentials or host memory paths into child tests.
    env = {k: v for k, v in os.environ.items()
           if k in ('PATH', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'LANG')}
    env.update(PYTHONPATH=str(REPO), HOME=str(root), USERPROFILE=str(root))
    return subprocess.run([sys.executable, '-c', code, str(root)],
                          cwd=REPO, env=env, capture_output=True, text=True,
                          timeout=30)


def seed(root, decision):
    (root / 'memory').mkdir(parents=True)
    (root / 'memory' / 'decision.md').write_text(decision)
    with sqlite3.connect(root / 'knowledge_graph.sqlite3') as db:
        db.execute('CREATE TABLE decisions (value TEXT, active INTEGER)')
        db.executemany('INSERT INTO decisions VALUES (?, ?)',
                       [('superseded choice', 0), (decision, 1)])


def assert_decision(root, decision):
    assert (root / 'memory' / 'decision.md').read_text() == decision
    with sqlite3.connect(root / 'knowledge_graph.sqlite3') as db:
        assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
        assert db.execute('SELECT value FROM decisions WHERE active=1').fetchall() == [(decision,)]
        assert db.execute('SELECT value FROM decisions WHERE active=0').fetchall() == [('superseded choice',)]


APPLY = '''
import sys
from harness.data_root_lock import DataRootLock
from harness.pending_restore import apply_before_agent
with DataRootLock(sys.argv[1]):
    apply_before_agent(sys.argv[1], 'synthetic-journey-key')
'''


def test_encrypted_export_restores_in_new_process_without_credentials(tmp_path):
    source, target = tmp_path / 'source', tmp_path / 'target'
    seed(source, 'Use SQLite for this project')
    seed(target, 'Old target choice')
    (source / '.env').write_text('SOURCE_SECRET=must-not-travel')
    (target / '.env').write_text('TARGET_SECRET=must-survive')
    blob = ms.seal_mind(KEY, ms.build_mind_zip(source))
    pr.stage(target, KEY, blob)
    assert_decision(target, 'Old target choice')
    result = child(target, APPLY)
    assert result.returncode == 0, result.stderr
    assert_decision(target, 'Use SQLite for this project')
    assert (target / '.env').read_text() == 'TARGET_SECRET=must-survive'
    assert not (target / pr.QUEUE).exists()
    assert list((target / 'vault_rescue').glob('restore-*.zip'))
    # A second process restart is an idempotent no-op.
    assert child(target, APPLY).returncode == 0
    assert_decision(target, 'Use SQLite for this project')


def test_process_death_mid_replacement_can_recover_original(tmp_path):
    source, target = tmp_path / 'source', tmp_path / 'target'
    seed(source, 'New choice')
    seed(target, 'Original choice')
    pr.stage(target, KEY, ms.seal_mind(KEY, ms.build_mind_zip(source)))
    crash = '''
import os, sys
from pathlib import Path
from harness import pending_restore as pr
from harness.data_root_lock import DataRootLock
original_atomic = pr._atomic
root = Path(sys.argv[1])
def crash_on_memory_write(path, blob):
    original_atomic(path, blob)
    if root / 'memory' in path.parents:
        os._exit(73)
pr._atomic = crash_on_memory_write
with DataRootLock(root):
    pr.apply_before_agent(root, 'synthetic-journey-key')
'''
    result = child(target, crash)
    assert result.returncode == 73, result.stderr
    assert (target / pr.QUEUE).exists()
    assert (target / 'vault_rescue' / pr.RESCUE).exists()
    # Real process exit releases the OS lock; offline recovery acquires it anew.
    recovery = child(target, '''
import sys
from harness.pending_restore import recover_from_rescue
recover_from_rescue(sys.argv[1])
''')
    assert recovery.returncode == 0, recovery.stderr
    assert_decision(target, 'Original choice')
    assert not (target / pr.QUEUE).exists()
    assert list((target / 'vault_rescue').glob('restore-*.zip'))
