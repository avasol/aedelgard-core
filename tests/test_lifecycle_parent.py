from harness import palace_lifecycle as life


def test_grouped_search_hits():
    calls = []
    class Collection:
        def get(self, *, include, ids=None, where=None):
            calls.append((ids, where))
            if ids:
                return dict(ids=['direct'], metadatas=[{}])
            rows = [dict(parent_drawer_id=p, chunk_index=i, **m)
                    for p, statuses in [('a', [{}, {'lifecycle_status':'active'}]),
                                        ('b', [{'lifecycle_status':'historical'}]*2),
                                        ('c', [{}, {'lifecycle_status':'superseded'}])]
                    for i, m in enumerate(statuses)]
            return dict(ids=list('123456'), metadatas=rows)
    page = [{'drawer_id': i} for i in ['direct', 'a', 'b', 'c', 'd', 'a']]
    out = life.annotate(page, Collection)
    assert calls == [(['direct','a','b','c','d'], None),
                     (None, {'parent_drawer_id': {'$in': list('abcd')}})]
    assert len(out) == 6 and not any(life.lifecycle_note(out[i]) for i in (0,1,5))
    assert 'RETIRED' in life.lifecycle_note(out[2])
    assert 'UNVERIFIED' in life.lifecycle_note(out[4])
    assert out[3].get('lifecycle') and life.lifecycle_note(out[3])
    assert all(len(d)==1 for d in page)
