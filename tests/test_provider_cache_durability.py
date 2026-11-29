"""Provider cache replacement must never destroy the previous offline copy."""
import json
import os
from pathlib import Path

import pytest
from harness import provider_table as table


def test_cache_commit_is_atomic_and_temp_is_same_directory(tmp_path, monkeypatch):
    dotenv = tmp_path / '.env'
    target = table._cache_path(dotenv)
    old = '{"previous": true}'
    target.write_text(old, encoding='utf-8')
    payload = {'providers': []}
    calls = []
    real_replace = os.replace

    def observe(source, dest):
        source, dest = Path(source), Path(dest)
        assert dest == target
        assert source.parent == target.parent
        assert source != target
        assert target.read_text(encoding='utf-8') == old
        assert json.loads(source.read_text(encoding='utf-8')) == payload
        calls.append(source)
        return real_replace(source, dest)

    monkeypatch.setattr(os, 'replace', observe)
    table._write_cache(dotenv, payload)
    assert len(calls) == 1
    assert json.loads(target.read_text(encoding='utf-8')) == payload
    assert set(tmp_path.iterdir()) == {target}


def test_failed_commit_preserves_cache_and_cleans_temp(tmp_path, monkeypatch):
    dotenv = tmp_path / '.env'
    target = table._cache_path(dotenv)
    old = '{"previous": true}'
    target.write_text(old, encoding='utf-8')

    def denied(*args, **kwargs):
        raise OSError('simulated replace failure')

    monkeypatch.setattr(os, 'replace', denied)
    table._write_cache(dotenv, {'providers': []})
    assert target.read_text(encoding='utf-8') == old
    assert set(tmp_path.iterdir()) == {target}


def test_invalid_encoding_preserves_cache_without_raising(tmp_path):
    dotenv = tmp_path / '.env'
    target = table._cache_path(dotenv)
    target.write_text('{"previous": true}', encoding='utf-8')
    table._write_cache(dotenv, {'bad': object()})
    assert target.read_text(encoding='utf-8') == '{"previous": true}'
    assert set(tmp_path.iterdir()) == {target}


def test_missing_directory_remains_best_effort(tmp_path):
    table._write_cache(tmp_path / 'absent' / '.env', {'providers': []})
