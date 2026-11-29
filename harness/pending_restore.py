"""Stage encrypted restores while running; apply only before agent startup.

A failed/interrupted apply leaves the request queued and prevents agent boot.
The original rescue is preserved across retries. No provider keys are restored.
"""
import io
import os
from pathlib import Path
import tempfile
import zipfile
import threading

_STAGE_LOCK = threading.Lock()

QUEUE = 'pending_restore.aedmind'
RESCUE = 'pending_restore_rescue.zip'


def _atomic(path, blob):
    fd, name = tempfile.mkstemp(prefix='.restore-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


class ContractError(ValueError):
    """The snapshot can never be applied by this body: it is unreadable, or
    it breaks the exact-restore contract. Deterministic, so retrying at every
    boot would only loop; the queue is set aside instead (2026-10-02)."""


def _check_plain(plain):
    try:
        with zipfile.ZipFile(io.BytesIO(plain)) as z:
            if z.testzip() is not None:
                raise ContractError('Corrupt restore archive')
            for item in z.infolist():
                rel = Path(item.filename)
                if rel.is_absolute() or '..' in rel.parts:
                    raise ContractError('Unsafe restore path')
    except zipfile.BadZipFile as e:
        raise ContractError(f'Not a restore archive: {e}') from e


def validate(key, blob):
    from harness.mind_sync import unseal_mind
    try:
        plain = unseal_mind(key, blob)
    except ValueError as e:
        raise ContractError(f'Cannot open the snapshot: {e}') from e
    _check_plain(plain)
    return plain


def _contract(plain, staged: Path):
    """THE one exact-restore contract (2026-10-02, Galadriel's R1): manifest
    complete, no duplicate entries, extracted count == manifest count. Used by
    the setup precheck AND by the apply, so a snapshot cannot pass one and
    fail the other. Extracts into `staged`; returns iter_mind_files(staged)."""
    from harness import mind_sync as ms
    import json
    with zipfile.ZipFile(io.BytesIO(plain)) as archive:
        try:
            manifest = json.loads(archive.read('MANIFEST.json'))
        except (KeyError, ValueError):
            raise ContractError('Exact restore requires a complete export manifest; export again with a compatible body')
        expected = set(ms._INCLUDE_AREAS) | set(ms._INCLUDE_ROOT_FILES)
        contents = manifest.get('contents') if isinstance(manifest, dict) else None
        if not isinstance(contents, list) or any(not isinstance(x, str) for x in contents) or set(contents) != expected:
            raise ContractError('Archive memory areas differ from this body; compatibility review required')
        count = manifest.get('files')
        if type(count) is not int or count < 1:
            raise ContractError('Archive lacks a valid portable file count')
        names = [item.filename for item in archive.infolist() if not item.is_dir()]
        if len(names) != len(set(names)):
            raise ContractError('Archive contains duplicate file entries')
    try:
        ms.restore_mind_zip(staged, plain)
    except ValueError as e:
        raise ContractError(str(e)) from e
    desired = list(ms.iter_mind_files(staged))
    # The adoption ledger (memory/gleaned_logs.json) is the only permitted derived file.
    derived = 1 if 'memory/gleaned_logs.json' not in names and (staged / 'memory' / 'gleaned_logs.json').is_file() else 0
    if not desired or len(desired) - derived != count:
        raise ContractError('Archive portable file count does not match its manifest')
    return desired


def exact_contract(plain) -> None:
    """Raise ContractError unless replace_portable_memory would accept `plain`."""
    _check_plain(plain)
    with tempfile.TemporaryDirectory(prefix='aedelgard-contract-') as scratch:
        _contract(plain, Path(scratch))


def stage(root, key, blob, plain=None):
    """Queue a sealed snapshot. Pass `plain` when the caller has already
    unsealed and checked it (the homecoming), so a 750 MB mind is not
    unsealed again here."""
    root = Path(root)
    if plain is None:
        validate(key, blob)
    with _STAGE_LOCK:
        if (root / QUEUE).exists():
            raise ValueError('A restore is already queued')
        # A prior successful apply may have cleared its queue but crashed
        # before archiving its rescue. Archive it before accepting a NEW job.
        _archive_rescue(root)
        _atomic(root / QUEUE, blob)
    return {'restore_pending': True, 'restart_required': True,
            'note': 'Encrypted snapshot queued. No memory files restored yet.'}


MAX_APPLY_ATTEMPTS = 3
ATTEMPTS = 'pending_restore.attempts'


def _set_aside(root, queue, reason):
    """Move a snapshot that can never apply out of the boot path, keeping its
    bytes and the reason beside it. The body then boots its current mind and
    the backup page shows why (2026-10-02, Galadriel's R1b)."""
    import time
    d = Path(root) / 'vault_rescue'
    d.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime('%Y%m%dT%H%M%S')
    os.replace(queue, d / f'failed-{stamp}.aedmind')
    (d / f'failed-{stamp}.txt').write_text(str(reason)[:2000] + '\n', encoding='utf-8')
    (Path(root) / ATTEMPTS).unlink(missing_ok=True)


def apply_before_agent(root, key):
    """Apply a queued restore before the agent starts. Returns True if applied.

    Never starts on a partially applied mind, and never bricks the body
    either (2026-10-02). A snapshot that can never apply (unreadable, or
    breaking the exact contract; all checked in scratch, before the live root
    is touched) is set aside to vault_rescue/failed-*.aedmind and the current
    mind boots. A failure after the root may have been touched restores the
    rescue copy first and boots that; the queue stays for a retry, at most
    MAX_APPLY_ATTEMPTS times. Only if the rescue itself cannot be put back
    does this raise."""
    from harness.mind_sync import build_mind_zip
    import logging
    log = logging.getLogger('aedelgard.restore')
    root = Path(root)
    queue = root / QUEUE
    if not queue.exists():
        return False
    try:
        plain = validate(key, queue.read_bytes())
    except ContractError as e:
        log.error('queued restore set aside, it can never apply: %s', e)
        _set_aside(root, queue, e)
        return False
    rescue = root / 'vault_rescue' / RESCUE
    rescue.parent.mkdir(parents=True, exist_ok=True)
    if not rescue.exists():
        _atomic(rescue, build_mind_zip(root))
    attempts_file = root / ATTEMPTS
    try:
        attempts = int(attempts_file.read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        attempts = 0
    try:
        replace_portable_memory(root, plain)
    except ContractError as e:
        # Raised only by the scratch preflight, before the root is touched.
        log.error('queued restore set aside, it can never apply: %s', e)
        _set_aside(root, queue, e)
        return False
    except Exception as e:  # noqa: BLE001 - the root may be partly replaced
        log.error('restore failed mid-apply (%s); putting the rescue copy back', e)
        _put_back(root, rescue.read_bytes())  # raises if even this fails
        attempts += 1
        if attempts >= MAX_APPLY_ATTEMPTS:
            _set_aside(root, queue, f'gave up after {attempts} attempts: {e}')
            _archive_rescue(root)
        else:
            attempts_file.write_text(str(attempts), encoding='utf-8')
        return False
    attempts_file.unlink(missing_ok=True)
    # Commit completion BEFORE moving the original rescue. If interrupted
    # before unlink, retry sees the same rescue. If interrupted after unlink,
    # the next stage archives that rescue before accepting a new request.
    queue.unlink()
    _archive_rescue(root)
    return True


def _put_back(root, rescue_plain):
    """Restore the rescue copy after a failed apply. A body that had no
    portable files at all has a rescue with files=0, which the exact
    contract (rightly) refuses as a restore source; putting THAT back means
    removing whatever the partial apply wrote."""
    import json
    from harness import mind_sync as ms
    try:
        with zipfile.ZipFile(io.BytesIO(rescue_plain)) as z:
            empty = json.loads(z.read('MANIFEST.json')).get('files') == 0
    except (KeyError, ValueError, zipfile.BadZipFile):
        empty = False
    if empty:
        for path, _ in list(ms.iter_mind_files(Path(root))):
            path.unlink()
        return
    replace_portable_memory(root, rescue_plain)


def _archive_rescue(root):
    import time
    rescue = Path(root) / 'vault_rescue' / RESCUE
    if rescue.exists():
        rescue.rename(rescue.with_name(f'restore-{time.time_ns()}.zip'))


def replace_portable_memory(root, plain):
    """Exact portable-file replacement, only while the agent is stopped.

    Extract completely before deleting anything. Preserve excluded credentials
    and forensic files. On failure the queue and original rescue remain, and
    startup raises; a retry deterministically completes the same snapshot.
    """
    from harness import mind_sync as ms
    root = Path(root).resolve()
    # Exact replacement requires a complete export contract. Older archives
    # may omit entire areas; absence must never be interpreted as deletion.
    with tempfile.TemporaryDirectory(prefix='aedelgard-restore-') as scratch:
        staged = Path(scratch)
        desired = _contract(plain, staged)
        existing = list(ms.iter_mind_files(root))
        targets = [root / rel for _, rel in desired] + [p for p, _ in existing]
        # Root SQLite sidecars are outside the portable allowlist but belong to
        # the database being replaced, never to the restored snapshot.
        for name in ms._INCLUDE_ROOT_FILES:
            for suffix in ('-wal', '-shm', '-journal'):
                sidecar = root / (name + suffix)
                if sidecar.exists() or sidecar.is_symlink():
                    targets.append(sidecar)
        for target in targets:
            if root not in target.resolve().parents:
                raise ContractError('Restore target escapes memory root')
            cursor = target
            while cursor != root:
                if cursor.is_symlink():
                    raise ContractError('Restore target contains a symlink')
                cursor = cursor.parent
        for path, _ in existing:
            path.unlink()
        for name in ms._INCLUDE_ROOT_FILES:
            for suffix in ('-wal', '-shm', '-journal'):
                (root / (name + suffix)).unlink(missing_ok=True)
        # Remove empty directories, not excluded content. This also resolves
        # an old directory where the snapshot now holds a file.
        for area in ms._INCLUDE_AREAS:
            base = root / area
            if base.is_dir():
                for path in sorted(base.rglob('*'), key=lambda p: len(p.parts), reverse=True):
                    if path.is_dir() and not path.is_symlink():
                        try:
                            path.rmdir()
                        except OSError:
                            pass
        for path, rel in desired:
            dest = root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            _atomic(dest, path.read_bytes())


def status(root) -> dict:
    root = Path(root)
    queue = root / QUEUE
    rescue = root / 'vault_rescue' / RESCUE
    rescue_dir = root / 'vault_rescue'
    archived = []
    if rescue_dir.is_dir():
        archived = [p.name for p in sorted(rescue_dir.glob('restore-*.zip'), reverse=True)]
    failed = []
    if rescue_dir.is_dir():
        for p in sorted(rescue_dir.glob('failed-*.aedmind'), reverse=True):
            note = p.with_suffix('.txt')
            try:
                reason = note.read_text(encoding='utf-8').strip()
            except OSError:
                reason = ''
            failed.append({'file': p.name, 'reason': reason})
    return {
        'pending_restore': queue.exists(),
        'rescue_available': rescue.exists(),
        'archived_rescues': archived,
        'failed_restores': failed,
    }


def cancel(root) -> bool:
    root = Path(root)
    queue = root / QUEUE
    with _STAGE_LOCK:
        if (root / "vault_rescue" / RESCUE).exists():
            raise ValueError("Restore may have started; recover offline instead of cancelling")
        if queue.exists():
            queue.unlink()
            return True
    return False


def recover_from_rescue(root) -> bool:
    """Offline only: exclude cooperative body processes for the entire rollback."""
    from harness.data_root_lock import DataRootLock
    with DataRootLock(root):
        return _recover_from_rescue_locked(root)


def _recover_from_rescue_locked(root) -> bool:
    root = Path(root).resolve()
    rescue = root / 'vault_rescue' / RESCUE
    if not rescue.exists():
        raise ValueError('No active rescue snapshot found to recover from')
    plain = rescue.read_bytes()
    replace_portable_memory(root, plain)
    queue = root / QUEUE
    if queue.exists():
        queue.unlink()
    _archive_rescue(root)
    return True


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Offline rescue recovery; close Aedelgard first.')
    parser.add_argument('data_root')
    parser.add_argument('--confirm', required=True, choices=['RECOVER FROM RESCUE'])
    args = parser.parse_args()
    recover_from_rescue(args.data_root)
    print('Rescue recovered. The original rescue archive is retained.')
