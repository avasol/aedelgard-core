import asyncio
import json
import pytest
from harness.notification_outbox import Outbox
from harness.notification_pump import drain


def test_conversation_survives_restart_and_cannot_rebind(tmp_path):
    b=Outbox(tmp_path); b.enqueue('a','notice',target='test',conversation='room-a')
    assert Outbox(tmp_path).get('a')['conversation']=='room-a'
    before=b.get('a')
    for kw in ({'conversation':'room-b'}, {}):
        with pytest.raises(ValueError): b.enqueue('a','notice',target='test',**kw)
    assert b.get('a')==before

@pytest.mark.parametrize('value',[None,'',True,[],{}])
def test_invalid_explicit_scope_never_writes(tmp_path,value):
    b=Outbox(tmp_path)
    with pytest.raises(ValueError): b.enqueue('a','notice',conversation=value)
    assert not list(tmp_path.glob('*.json'))


def test_pump_preserves_scope_and_legacy_omission(tmp_path):
    b=Outbox(tmp_path)
    b.enqueue('scoped','notice',target=None,conversation='room-a')
    b.enqueue('legacy','legacy',target=None)
    calls=[]
    class Hub:
        async def deliver_receipt(self,message,**kw):
            calls.append((message,kw))
            return dict(local_recorded=True,external_target=None,external_delivered=[],external_status='not_configured')
    asyncio.run(drain(Outbox(tmp_path),Hub(),now=10**12))
    bymsg=dict(calls)
    assert bymsg['notice']['conversation']=='room-a'
    assert 'conversation' not in bymsg['legacy']
    assert b.get('scoped')['state']=='complete'


def test_corrupt_explicit_scope_is_not_downgraded_to_legacy(tmp_path):
    b=Outbox(tmp_path); b.enqueue('a','notice')
    path=next(tmp_path.glob('*.json')); data=json.loads(path.read_text())
    data['conversation']=None; path.write_text(json.dumps(data))
    assert b.pending(10**12)==[]
