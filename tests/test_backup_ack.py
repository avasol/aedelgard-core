"""Offline contract: only an exact unacknowledged upload can repair custody."""
import json
from types import SimpleNamespace

import pytest

from harness import mind_sync as ms


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    ledger = tmp_path / 'sync_receipts.jsonl'
    old = {'event': 'push', 'sha256': 'a'*64, 'mind_id': 'local'}
    ledger.write_text(json.dumps(old)+'\n')
    meta = dict(exists=True, mind_id='local', sha256=old['sha256'], size=12)
    monkeypatch.setattr(ms, 'mind_identity', lambda root: 'local')
    monkeypatch.setattr(ms, 'build_mind_zip_to_file', lambda root, path: path.write_bytes(b'test'))
    def seal(key, src, dst):
        dst.write_bytes(b'test')
        return 'b'*64, 4
    monkeypatch.setattr(ms, 'seal_mind_file', seal)
    calls = []
    def upload(method, path, **kw):
        if path == '/v1/sync/mind/presign':
            return SimpleNamespace(status_code=404, text='not found')
        calls.append(method)
        meta.update(sha256=kw['headers']['X-Mind-SHA256'], size=4)
        if len(calls) == 1:
            raise ConnectionError('lost response')
        return SimpleNamespace(status_code=200, json=lambda: dict(meta))
    def push():
        c = ms.MindSyncClient.__new__(ms.MindSyncClient)
        c._meta_or_empty = lambda: dict(meta)
        c._seal_key = lambda: 'synthetic'
        c._request = upload
        return c.push(tmp_path)
    return ledger, meta, calls, push


def test_lost_response(scenario, tmp_path):
    ledger, meta, calls, push = scenario
    with pytest.raises(ConnectionError):
        push()
    assert ms.vault_is_ahead(tmp_path, meta)
    assert push()['forced'] is False
    rows = [json.loads(x) for x in ledger.read_text().splitlines()]
    assert len([r for r in rows if r.get('recovered') and r['sha256']==meta['sha256']]) == 1
    assert not ms.vault_is_ahead(tmp_path, meta)
    assert not push()['forced']
    assert sum('"recovered": true' in x for x in ledger.read_text().splitlines()) == 1


@pytest.mark.parametrize('change', ['size', 'mind_id', 'sha256', 'restore'])
def test_divergence_stays_blocked(scenario, change):
    ledger, meta, calls, push = scenario
    with pytest.raises(ConnectionError):
        push()
    if change == 'restore':
        with ledger.open('a') as f:
            f.write(json.dumps({'event':'restore','vault_sha256':'c'*64})+'\n')
    else:
        meta[change] = 5 if change == 'size' else 'c'*64
    with pytest.raises(ms.VaultOccupied):
        push()
    assert calls == ['POST']


def test_no_upload_if_intent_not_durable(scenario, monkeypatch):
    _, _, calls, push = scenario
    monkeypatch.setattr(ms.MindSyncClient, '_write_receipt', staticmethod(lambda *args: ''))
    with pytest.raises(OSError):
        push()
    assert not calls


def test_missing_size_not_proof(scenario):
    _, meta, calls, push = scenario
    with pytest.raises(ConnectionError):
        push()
    meta.pop('size')
    with pytest.raises(ms.VaultAhead):
        push()
    assert calls == ['POST']
