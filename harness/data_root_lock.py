"""Lifetime exclusive lock for cooperative body processes sharing a data root.

OS locks release after exit/crash. Do not unlink the lock file: replacing its
inode would allow two processes to lock different files at the same path.
This does not constrain older binaries or unrelated programs.
"""
import os
from pathlib import Path

NAME = '.body-data.lock'


class DataRootLock:
    def __init__(self, root):
        self.path = Path(root).resolve() / NAME
        self._file = None

    def acquire(self):
        if self._file is not None:
            return self
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        f = os.fdopen(fd, 'r+b', buffering=0)
        try:
            if os.name == 'nt':
                import msvcrt
                # Windows byte-range locking requires a byte to exist.
                if os.fstat(fd).st_size == 0:
                    f.write(b'0')
                f.seek(0)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            f.close()
            raise RuntimeError('Another process owns this memory directory. Close it before starting or restoring.') from exc
        self._file = f
        return self

    def release(self):
        if self._file is None:
            return
        f = self._file
        self._file = None
        try:
            if os.name == 'nt':
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        finally:
            f.close()

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()
