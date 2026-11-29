"""N2a durable delivery facts; no model or transport involved."""
import importlib
from concurrent.futures import ThreadPoolExecutor
import pytest


def box(root):
    return importlib.import_module('harness.notification_outbox').Outbox(root)


def enqueue(b, id='job:1', target='discord', message='Worker finished; review pending.'):
    return b.enqueue(id, message=message, event='drone', target=target, source_id='worker-1')


def receipt(local=True, status='failed', target='discord'):
    return dict(local_recorded=local, external_status=status, external_target=target,
                external_delivered=[target] if status=='delivered' else [])


def test_restart_and_duplicate_identity(tmp_path):
    b=box(tmp_path); enqueue(b)
    assert box(tmp_path).get('job:1')['state']=='pending'
    enqueue(b)
    assert len(b.pending(now=10**12))==1
    with pytest.raises(ValueError): enqueue(b, message='changed')
    assert b.get('job:1')['attempts']==0


def test_partial_success_sticky_and_backoff(tmp_path):
    b=box(tmp_path); enqueue(b)
    b.record('job:1', receipt(), now=100)
    r=box(tmp_path).get('job:1')
    assert r['local_recorded'] and r['state']=='pending' and r['attempts']==1
    assert 100 < r['next_attempt_at'] <= 400
    assert b.pending(now=100)==[]
    b.record('job:1', receipt(False,'delivered'), now=500)
    assert b.get('job:1')['state']=='complete'
    assert b.pending(now=10**12)==[]


def test_local_only_vs_temporarily_missing_external(tmp_path):
    b=box(tmp_path); enqueue(b, target=None)
    b.record('job:1', receipt(True,'not_configured',None), now=100)
    assert b.get('job:1')['state']=='complete'
    enqueue(b,'configured')
    b.record('configured', receipt(True,'not_configured',None), now=100)
    assert b.get('configured')['state']=='pending'
    assert b.get('configured')['target']=='discord'


def test_target_mismatch_cannot_reroute(tmp_path):
    b=box(tmp_path); enqueue(b); before=b.get('job:1')
    with pytest.raises(ValueError): b.record('job:1',receipt(True,'delivered','other'),now=100)
    assert b.get('job:1')==before


def test_bounded_failures_and_missing_local(tmp_path):
    b=box(tmp_path); enqueue(b)
    for i in range(5): b.record('job:1',receipt(False,'delivered'),now=100+i*500)
    assert b.get('job:1')['state']=='needs_attention'
    assert b.pending(now=10**12)==[]


def test_concurrent_ids_safe_names_and_corruption(tmp_path):
    b=box(tmp_path)
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(lambda i: enqueue(b, '../escape/'+str(i)), range(20)))
    assert len(box(tmp_path).pending(now=10**12))==20
    (tmp_path/'broken.json').write_text('{bad')
    assert len(box(tmp_path).pending(now=10**12))==20
    assert not (tmp_path.parent/'escape').exists()


@pytest.mark.parametrize('bad', [
    receipt(True, 'delivered', None),
    dict(local_recorded=True, external_status='delivered', external_target='discord', external_delivered=[]),
    dict(local_recorded='false', external_status='failed', external_target='discord', external_delivered=[]),
])
def test_inconsistent_receipt_cannot_claim_delivery(tmp_path, bad):
    b=box(tmp_path); enqueue(b); before=b.get('job:1')
    with pytest.raises(ValueError):
        b.record('job:1', bad, now=100)
    assert b.get('job:1')==before


def test_structurally_corrupt_record_cannot_break_queue(tmp_path):
    import json
    b=box(tmp_path); enqueue(b)
    (tmp_path/'invalid.json').write_text(json.dumps({'state':'pending','next_attempt_at':'tomorrow'}))
    records=b.pending(now=10**12)
    assert len(records)==1 and records[0]['id']=='job:1'


def test_corrupt_identity_never_reused_or_retried(tmp_path):
    import hashlib
    import json
    b=box(tmp_path); enqueue(b)
    path=tmp_path/(hashlib.sha256(b'job:1').hexdigest()+'.json')
    data=json.loads(path.read_text()); data['id']='different-id'
    path.write_text(json.dumps(data)); original=path.read_bytes()
    assert b.pending(now=10**12)==[]
    with pytest.raises(ValueError): enqueue(b)
    assert path.read_bytes()==original


@pytest.mark.parametrize('field,value', [('state', []), ('external_status', {}), ('created_at', 10**400)])
def test_corrupt_field_types_are_isolated(tmp_path, field, value):
    import json
    import hashlib
    b=box(tmp_path); enqueue(b); enqueue(b, 'healthy')
    path=tmp_path/(hashlib.sha256(b'job:1').hexdigest()+'.json')
    data=json.loads(path.read_text()); data[field]=value
    path.write_text(json.dumps(data))
    assert [r['id'] for r in b.pending(now=10**12)]==['healthy']
    assert b.get('job:1') is None


def test_invalid_utf8_is_isolated(tmp_path):
    b=box(tmp_path); enqueue(b)
    (tmp_path/'invalid.json').write_bytes(b'\xff')
    assert len(b.pending(now=10**12))==1


def test_invalid_enqueue_does_not_persist_corruption(tmp_path):
    b=box(tmp_path)
    with pytest.raises(ValueError):
        enqueue(b, message={'not':'a string'})
    assert list(tmp_path.glob('*.json'))==[]


def test_local_only_requires_local_ack(tmp_path):
    b=box(tmp_path); enqueue(b,target=None)
    result=b.record('job:1',receipt(False,'not_configured',None),now=100)
    assert result['state']=='pending'


def test_delivery_list_must_include_bound_target(tmp_path):
    b=box(tmp_path); enqueue(b); before=b.get('job:1')
    bad=dict(local_recorded=True,external_status='delivered',external_target='discord',external_delivered=['unrelated'])
    with pytest.raises(ValueError): b.record('job:1',bad,now=100)
    assert b.get('job:1')==before


def test_missing_optional_fields_are_corruption(tmp_path):
    import json, hashlib
    b=box(tmp_path); enqueue(b)
    path=tmp_path/(hashlib.sha256(b'job:1').hexdigest()+'.json')
    data=json.loads(path.read_text()); del data['event']; path.write_text(json.dumps(data))
    assert b.pending(now=10**12)==[]


def test_deep_json_is_isolated(tmp_path):
    b=box(tmp_path); enqueue(b)
    (tmp_path/'deep.json').write_text('['*2000+'0'+']'*2000)
    assert len(b.pending(now=10**12))==1


def test_not_configured_cannot_name_transport(tmp_path):
    b=box(tmp_path); enqueue(b); before=b.get('job:1')
    with pytest.raises(ValueError):
        b.record('job:1',receipt(True,'not_configured','discord'),now=100)
    assert b.get('job:1')==before


def test_nullable_event_roundtrips(tmp_path):
    b=box(tmp_path)
    b.enqueue('plain','notice',None,None,None)
    assert b.get('plain')['event'] is None
    assert b.record('plain',receipt(True,'not_configured',None),now=100)['state']=='complete'


@pytest.mark.parametrize('status',[[],{}])
def test_malformed_receipt_status_is_value_error(tmp_path,status):
    b=box(tmp_path); enqueue(b); before=b.get('job:1')
    with pytest.raises(ValueError):
        b.record('job:1',receipt(True,status,'discord'),now=100)
    assert b.get('job:1')==before


@pytest.mark.parametrize('target,status',[('discord','pending'),(None,'not_configured')])
def test_initial_status_contract(tmp_path,target,status):
    b=box(tmp_path); result=enqueue(b,target=target)
    assert b.get('job:1')['external_status']==status


@pytest.mark.parametrize('now',[float('nan'),float('inf'),True])
def test_invalid_record_time_cannot_corrupt(tmp_path,now):
    b=box(tmp_path); enqueue(b); before=b.get('job:1')
    with pytest.raises(ValueError): b.record('job:1',receipt(True,'delivered','discord'),now=now)
    assert b.get('job:1')==before
