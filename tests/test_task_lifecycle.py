import concurrent.futures
import hashlib
import pytest
from harness.task_lifecycle import TaskStore


def test_persist_scope_and_copy(tmp_path):
    s=TaskStore(tmp_path)
    s.put('a','one','running'); s.put('b','two','reviewing')
    assert TaskStore(tmp_path).snapshot('one') == [{'id':'a','phase':'running'}]
    got=s.snapshot('one'); got[0]['phase']='completed'
    assert s.snapshot('one')[0]['phase']=='running'
    assert s.snapshot('empty')==[]


def test_recovery_requires_explicit_resume(tmp_path):
    s=TaskStore(tmp_path)
    phases=['running','queued','result_ready','reviewing','waiting_user','interrupted','completed']
    for p in phases: s.put(p,'one',p)
    s.recover()
    actual={r['id']:r['phase'] for r in s.snapshot('one')}
    assert actual=={p:p if p in ('waiting_user','completed') else 'interrupted' for p in phases}
    s.put('running','one','reviewing')
    assert {r['id']:r['phase'] for r in s.snapshot('one')}['running']=='reviewing'


@pytest.mark.parametrize('args',[(True,'one','running'),('','one','running'),('a','','running'),('a',None,'running'),('a','one',[]),('a','one','idle')])
def test_invalid_never_persisted(tmp_path,args):
    s=TaskStore(tmp_path)
    with pytest.raises(ValueError): s.put(*args)
    assert s.snapshot('one')==[]


def test_bound_conversation(tmp_path):
    s=TaskStore(tmp_path); s.put('a','one','running')
    with pytest.raises(ValueError): TaskStore(tmp_path).put('a','two','completed')
    assert s.snapshot('one')==[{'id':'a','phase':'running'}]


@pytest.mark.parametrize('raw',[b'{',b'\xff',b'{}',b'{"id":"other","conversation":"one","phase":"running"}'])
def test_corruption_fails_closed(tmp_path,raw):
    s=TaskStore(tmp_path); s.put('a','one','running')
    path=tmp_path/(hashlib.sha256(b'a').hexdigest()+'.json'); path.write_bytes(raw)
    with pytest.raises(ValueError): s.snapshot('one')
    with pytest.raises(ValueError): s.put('a','one','completed')
    assert path.read_bytes()==raw


def test_safe_ids_concurrent_instances(tmp_path):
    def put(i): TaskStore(tmp_path).put('../task/'+str(i),'one','queued')
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool: list(pool.map(put,range(30)))
    assert len(TaskStore(tmp_path).snapshot('one'))==30
    assert all(p.parent==tmp_path and len(p.stem)==64 for p in tmp_path.iterdir())
