import subprocess
import sys
from pathlib import Path
from harness.data_root_lock import DataRootLock

ROOT = Path(__file__).resolve().parents[1]
CODE = '''
import sys
from harness.data_root_lock import DataRootLock
try:
    lock = DataRootLock(sys.argv[1]).acquire()
except RuntimeError:
    sys.exit(23)
lock.release()
'''


def child(root):
    return subprocess.run([sys.executable, '-c', CODE, str(root)], cwd=ROOT,
                          capture_output=True, text=True, timeout=10)


def test_other_process_refused_then_allowed_after_release(tmp_path):
    with DataRootLock(tmp_path):
        assert child(tmp_path).returncode == 23
    assert child(tmp_path).returncode == 0


def test_lock_released_after_process_killed(tmp_path):
    code = '''
import sys,time
from harness.data_root_lock import DataRootLock
lock=DataRootLock(sys.argv[1]).acquire()
print('locked', flush=True)
time.sleep(30)
'''
    proc = subprocess.Popen([sys.executable, '-c', code, str(tmp_path)], cwd=ROOT,
                            stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == 'locked'
        assert child(tmp_path).returncode == 23
        proc.kill()
        proc.wait(timeout=5)
        assert child(tmp_path).returncode == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        proc.stdout.close()


def test_lock_name_excluded_from_exports():
    from harness.mind_sync import _EXCLUDE_NAMES
    from harness.data_root_lock import NAME
    assert NAME in _EXCLUDE_NAMES
