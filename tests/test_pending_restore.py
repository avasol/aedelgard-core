from unittest.mock import patch
import pytest
from harness import pending_restore as pr


def test_stage_never_writes_live_memory(tmp_path):
    live = tmp_path / 'memory'
    live.mkdir()
    (live / 'test.md').write_text('original')
    with patch.object(pr, 'validate', return_value=b'zip'):
        assert pr.stage(tmp_path, 'key', b'encrypted')['restore_pending']
    assert (live / 'test.md').read_text() == 'original'
    assert (tmp_path / pr.QUEUE).read_bytes() == b'encrypted'


def test_failed_apply_keeps_queue_and_original_rescue(tmp_path):
    (tmp_path / pr.QUEUE).write_bytes(b'encrypted')
    with patch.object(pr, 'validate', return_value=b'zip'), \
         patch('harness.mind_sync.build_mind_zip', return_value=b'original') as build, \
         patch('harness.pending_restore.replace_portable_memory', side_effect=OSError('disk failure')):
        for _ in range(2):
            with pytest.raises(OSError):
                pr.apply_before_agent(tmp_path, 'key')
        assert build.call_count == 1
    assert (tmp_path / pr.QUEUE).exists()
    assert (tmp_path / 'vault_rescue' / pr.RESCUE).read_bytes() == b'original'


def test_success_clears_queue_and_preserves_rescue(tmp_path):
    (tmp_path / pr.QUEUE).write_bytes(b'encrypted')
    with patch.object(pr, 'validate', return_value=b'zip'), \
         patch('harness.mind_sync.build_mind_zip', return_value=b'original'), \
         patch('harness.pending_restore.replace_portable_memory') as restore:
        assert pr.apply_before_agent(tmp_path, 'key')
        restore.assert_called_once_with(tmp_path, b'zip')
    assert not (tmp_path / pr.QUEUE).exists()
    assert list((tmp_path / 'vault_rescue').glob('restore-*.zip'))


def encrypted_archive(files):
    import io, zipfile
    from harness.mind_sync import seal_mind
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        for name, content in files.items():
            z.writestr(name, content)
        import json
        from harness import mind_sync as ms
        portable = [name for name in files if (name.split('/')[0] in ms._INCLUDE_AREAS or name in ms._INCLUDE_ROOT_FILES) and not ms._is_excluded(__import__('pathlib').Path(name))]
        z.writestr('MANIFEST.json', json.dumps({'contents': list(ms._INCLUDE_AREAS) + list(ms._INCLUDE_ROOT_FILES), 'files': len(portable)}))
    return seal_mind('synthetic-restore-key', buf.getvalue())


def test_real_encrypted_restore_and_rescue(tmp_path):
    import zipfile
    (tmp_path / 'memory').mkdir()
    (tmp_path / 'memory' / 'record.md').write_text('original')
    (tmp_path / '.env').write_text('PRIVATE=keep')
    blob = encrypted_archive({'memory/record.md': 'restored', '.env': 'PRIVATE=replace'})
    pr.stage(tmp_path, 'synthetic-restore-key', blob)
    assert (tmp_path / 'memory' / 'record.md').read_text() == 'original'
    assert pr.apply_before_agent(tmp_path, 'synthetic-restore-key')
    assert (tmp_path / 'memory' / 'record.md').read_text() == 'restored'
    assert (tmp_path / '.env').read_text() == 'PRIVATE=keep'
    rescue = next((tmp_path / 'vault_rescue').glob('restore-*.zip'))
    with zipfile.ZipFile(rescue) as z:
        assert z.read('memory/record.md') == b'original'
        assert pr.QUEUE not in z.namelist()


def test_wrong_key_preserves_pending_snapshot(tmp_path):
    # 2026-10-02: a snapshot this key cannot open would fail at EVERY boot.
    # It is set aside with its bytes intact and the reason, and the body boots.
    blob = encrypted_archive({'memory/a.md': 'test'})
    pr.stage(tmp_path, 'synthetic-restore-key', blob)
    assert pr.apply_before_agent(tmp_path, 'wrong-key') is False
    assert not (tmp_path / pr.QUEUE).exists()
    failed = next((tmp_path / 'vault_rescue').glob('failed-*.aedmind'))
    assert failed.read_bytes() == blob
    assert failed.with_suffix('.txt').read_text().strip()
    assert not (tmp_path / 'memory').exists()


def test_symlink_refused_before_any_restore_write(tmp_path):
    from harness.mind_sync import restore_mind_zip
    import io, zipfile
    root = tmp_path / 'root'; root.mkdir()
    outside = tmp_path / 'outside'; outside.mkdir()
    (root / 'memory').symlink_to(outside, target_is_directory=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('config/first.md', 'must not write')
        z.writestr('memory/escape.md', 'escape')
    with pytest.raises(ValueError):
        restore_mind_zip(root, buf.getvalue())
    assert not (root / 'config').exists()
    assert not (outside / 'escape.md').exists()


def test_concurrent_stage_only_accepts_one(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    blob = encrypted_archive({'memory/a.md': 'test'})
    def attempt(_):
        try:
            pr.stage(tmp_path, 'synthetic-restore-key', blob)
            return True
        except ValueError:
            return False
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(attempt, range(4))) == 1


def test_crash_before_queue_cleanup_keeps_original_rescue(tmp_path):
    queue = tmp_path / pr.QUEUE
    queue.write_bytes(b'encrypted')
    original_unlink = type(queue).unlink
    def crash_unlink(path, *args, **kwargs):
        if path == queue:
            raise OSError('simulated cleanup crash')
        return original_unlink(path, *args, **kwargs)
    with patch.object(pr, 'validate', return_value=b'zip'), \
         patch('harness.mind_sync.build_mind_zip', return_value=b'original') as build, \
         patch('harness.pending_restore.replace_portable_memory'), \
         patch.object(type(queue), 'unlink', crash_unlink):
        with pytest.raises(OSError):
            pr.apply_before_agent(tmp_path, 'key')
    assert queue.exists()
    assert (tmp_path / 'vault_rescue' / pr.RESCUE).read_bytes() == b'original'
    with patch.object(pr, 'validate', return_value=b'zip'), \
         patch('harness.mind_sync.build_mind_zip', side_effect=AssertionError('must retain original rescue')), \
         patch('harness.pending_restore.replace_portable_memory'):
        assert pr.apply_before_agent(tmp_path, 'key')
    assert not queue.exists()


def test_crash_after_completion_archives_rescue_before_next_job(tmp_path):
    (tmp_path / pr.QUEUE).write_bytes(b'encrypted')
    with patch.object(pr, 'validate', return_value=b'zip'), \
         patch('harness.mind_sync.build_mind_zip', return_value=b'original'), \
         patch('harness.pending_restore.replace_portable_memory'), \
         patch.object(pr, '_archive_rescue', side_effect=OSError('simulated archive crash')):
        with pytest.raises(OSError):
            pr.apply_before_agent(tmp_path, 'key')
    assert not (tmp_path / pr.QUEUE).exists()
    assert (tmp_path / 'vault_rescue' / pr.RESCUE).read_bytes() == b'original'
    with patch.object(pr, 'validate', return_value=b'zip'):
        pr.stage(tmp_path, 'key', b'new-encrypted')
    assert not (tmp_path / 'vault_rescue' / pr.RESCUE).exists()
    assert next((tmp_path / 'vault_rescue').glob('restore-*.zip')).read_bytes() == b'original'


def test_exact_replace_removes_stale_files_but_keeps_secrets(tmp_path):
    (tmp_path / 'memory').mkdir()
    (tmp_path / 'memory' / 'stale.md').write_text('old context')
    (tmp_path / 'memory' / '.env').write_text('excluded secret')
    (tmp_path / 'knowledge_graph.sqlite3-wal').write_bytes(b'stale journal')
    (tmp_path / 'knowledge_graph.sqlite3-shm').write_bytes(b'stale index')
    blob = encrypted_archive({'memory/fresh.md': 'new context'})
    pr.stage(tmp_path, 'synthetic-restore-key', blob)
    pr.apply_before_agent(tmp_path, 'synthetic-restore-key')
    assert not (tmp_path / 'memory' / 'stale.md').exists()
    assert not (tmp_path / 'knowledge_graph.sqlite3-wal').exists()
    assert not (tmp_path / 'knowledge_graph.sqlite3-shm').exists()
    assert (tmp_path / 'memory' / '.env').read_text() == 'excluded secret'
    assert (tmp_path / 'memory' / 'fresh.md').read_text() == 'new context'


def test_empty_restore_refuses_before_deleting(tmp_path):
    (tmp_path / 'memory').mkdir()
    (tmp_path / 'memory' / 'original.md').write_text('keep')
    blob = encrypted_archive({'.env': 'not memory'})
    pr.stage(tmp_path, 'synthetic-restore-key', blob)
    assert pr.apply_before_agent(tmp_path, 'synthetic-restore-key') is False
    assert (tmp_path / 'memory' / 'original.md').read_text() == 'keep'
    assert not (tmp_path / pr.QUEUE).exists()
    assert list((tmp_path / 'vault_rescue').glob('failed-*.aedmind'))
    assert pr.status(tmp_path)['failed_restores'][0]['reason']


@pytest.mark.parametrize('manifest', [None, {'contents': ['memory'], 'files': 1},
    {'contents': ['config', 'memory', 'palace', 'skills', 'tower', 'knowledge_graph.sqlite3'], 'files': 99}])
def test_incomplete_archive_refused_before_delete(tmp_path, manifest):
    import io, zipfile, json
    (tmp_path / 'memory').mkdir()
    original = tmp_path / 'memory' / 'original.md'
    original.write_text('must survive')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('memory/new.md', 'new')
        if manifest is not None:
            z.writestr('MANIFEST.json', json.dumps(manifest))
    with pytest.raises(ValueError):
        pr.replace_portable_memory(tmp_path, buf.getvalue())
    assert original.read_text() == 'must survive'
    assert not (tmp_path / 'memory' / 'new.md').exists()


def test_interrupted_real_replacement_retries_same_snapshot(tmp_path):
    (tmp_path / 'memory').mkdir()
    (tmp_path / 'memory' / 'original.md').write_text('original')
    blob = encrypted_archive({'memory/one.md': 'one', 'memory/two.md': 'two'})
    pr.stage(tmp_path, 'synthetic-restore-key', blob)
    real_atomic = pr._atomic
    def fail_second(path, content):
        if path.name == 'two.md':
            raise OSError('simulated interrupted file install')
        real_atomic(path, content)
    with patch.object(pr, '_atomic', side_effect=fail_second):
        # 2026-10-02: a mid-apply failure puts the rescue copy back and boots
        # it (never a partial mind, never a dead body); the queue stays.
        assert pr.apply_before_agent(tmp_path, 'synthetic-restore-key') is False
    assert (tmp_path / 'memory' / 'original.md').read_text() == 'original'
    assert not (tmp_path / 'memory' / 'one.md').exists()
    assert (tmp_path / pr.QUEUE).exists()
    rescue_before = (tmp_path / 'vault_rescue' / pr.RESCUE).read_bytes()
    assert pr.apply_before_agent(tmp_path, 'synthetic-restore-key')
    assert (tmp_path / 'memory' / 'one.md').read_text() == 'one'
    assert (tmp_path / 'memory' / 'two.md').read_text() == 'two'
    assert not (tmp_path / 'memory' / 'original.md').exists()
    assert next((tmp_path / 'vault_rescue').glob('restore-*.zip')).read_bytes() == rescue_before


def test_pending_restore_status_and_cancel(tmp_path):
    assert pr.status(tmp_path) == {
        'pending_restore': False,
        'rescue_available': False,
        'archived_rescues': [],
        'failed_restores': [],
    }
    blob = encrypted_archive({'memory/note.md': 'content'})
    pr.stage(tmp_path, 'synthetic-restore-key', blob)
    status_staged = pr.status(tmp_path)
    assert status_staged['pending_restore'] is True
    assert status_staged['rescue_available'] is False

    assert pr.cancel(tmp_path) is True
    assert pr.status(tmp_path)['pending_restore'] is False
    assert pr.cancel(tmp_path) is False


def test_recover_from_rescue(tmp_path):
    (tmp_path / 'memory').mkdir()
    (tmp_path / 'memory' / 'precious.md').write_text('original-precious')
    # Build a rescue archive as would happen before a restore
    from harness.mind_sync import build_mind_zip
    rescue_dir = tmp_path / 'vault_rescue'
    rescue_dir.mkdir()
    (rescue_dir / pr.RESCUE).write_bytes(build_mind_zip(tmp_path))
    (tmp_path / pr.QUEUE).write_bytes(b'pending-bad-blob')

    # Simulate memory corruption during partial restore
    (tmp_path / 'memory' / 'precious.md').unlink()
    (tmp_path / 'memory' / 'corrupt.md').write_text('partial')

    assert pr.recover_from_rescue(tmp_path) is True
    assert (tmp_path / 'memory' / 'precious.md').read_text() == 'original-precious'
    assert not (tmp_path / 'memory' / 'corrupt.md').exists()
    assert not (tmp_path / pr.QUEUE).exists()
    assert not (rescue_dir / pr.RESCUE).exists()
    assert len(list(rescue_dir.glob('restore-*.zip'))) == 1


def test_offline_recovery_refuses_running_body_without_writes(tmp_path):
    from harness.data_root_lock import DataRootLock
    (tmp_path / pr.QUEUE).write_bytes(b'pending')
    with DataRootLock(tmp_path):
        with pytest.raises(RuntimeError, match='Another process'):
            pr.recover_from_rescue(tmp_path)
    assert (tmp_path / pr.QUEUE).read_bytes() == b'pending'


def test_cancel_refuses_possible_partial_restore(tmp_path):
    rescue = tmp_path / 'vault_rescue' / pr.RESCUE
    rescue.parent.mkdir()
    rescue.write_bytes(b'original')
    (tmp_path / pr.QUEUE).write_bytes(b'pending')
    with pytest.raises(ValueError, match='may have started'):
        pr.cancel(tmp_path)
    assert (tmp_path / pr.QUEUE).read_bytes() == b'pending'
    assert rescue.read_bytes() == b'original'
