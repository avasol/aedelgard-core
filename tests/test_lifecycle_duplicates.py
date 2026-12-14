import pytest
from harness import palace, palace_lifecycle as life


@pytest.mark.parametrize('history', [False, True])
def test_one_distinct_lookup_keeps_order_and_filters(monkeypatch, history):
    calls = []

    class Collection:
        def get(self, ids, include):
            calls.append(ids)
            if len(ids) != len(set(ids)):
                raise ValueError('duplicate')
            return dict(ids=['c', 'b', 'a'], metadatas=[{}, {'lifecycle_status': 'historical'},
                        {'lifecycle_status': 'superseded'}])

    monkeypatch.setattr(palace, '_drawers_collection', Collection)
    page = [{'drawer_id': k} for k in 'abac']
    out = life.annotate(page, Collection) if history else palace._drop_inactive(page)
    assert calls == [list('abc')]
    assert [d['drawer_id'] for d in out] == list('abac' if history else 'c')
    if history:
        assert [d['lifecycle']['status'] for d in out[:3]] == ['superseded', 'historical', 'superseded']
    assert not life.lifecycle_note(out[-1])


@pytest.mark.parametrize('history', [False, True])
@pytest.mark.parametrize('mode', ['error', 'missing', 'absent', 'null'])
def test_unverified_not_silently_current(monkeypatch, history, mode):
    class Collection:
        def get(self, ids, include):
            if mode == 'error':
                raise RuntimeError('busy')
            if mode == 'null':
                return dict(ids=['a'], metadatas=[None])
            return dict(ids=[], metadatas=[])

    factory = (lambda: None) if mode == 'absent' else Collection
    monkeypatch.setattr(palace, '_drawers_collection', factory)
    page = [{'drawer_id': 'a'}]
    out = life.annotate(page, factory) if history else palace._drop_inactive(page)
    assert 'UNVERIFIED' in life.lifecycle_note(out[0])
