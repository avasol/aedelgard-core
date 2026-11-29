import asyncio
import pytest
from harness.notification_outbox import Outbox
from harness.notification_pump import drain

class Hub:
    def __init__(self, fail=False): self.calls=[]; self.fail=fail
    async def deliver_receipt(self,message,**kw):
        self.calls.append((message,kw))
        if self.fail: raise OSError('offline')
        target=kw['target']
        return dict(local_recorded=kw['journal'],external_target=target,external_delivered=[target] if target else [],external_status='delivered' if target else 'not_configured')

def test_restart_retry_bound_no_model(tmp_path):
    box=Outbox(tmp_path);box.enqueue('a','notice','drone','discord','job')
    h=Hub(True); asyncio.run(drain(box,h,now=10**12))
    assert box.get('a')['state']=='pending'
    h=Hub(); asyncio.run(drain(Outbox(tmp_path),h,now=10**12+400))
    assert box.get('a')['state']=='complete'
    assert h.calls[0][1]['target']=='discord'
    asyncio.run(drain(box,h,now=10**12+800)); assert len(h.calls)==1

def test_partial_local_not_repeated(tmp_path):
    b=Outbox(tmp_path); b.enqueue('a','notice','drone','discord','job')
    b.record('a',dict(local_recorded=True,external_target='discord',external_delivered=[],external_status='failed'),now=100)
    h=Hub();asyncio.run(drain(b,h,now=10**12))
    assert h.calls[0][1]['journal'] is False
    assert b.get('a')['state']=='complete'

def test_cancel_leaves_retryable(tmp_path):
    b=Outbox(tmp_path); b.enqueue('a','notice','drone',None,'job')
    class Cancel(Hub):
        async def deliver_receipt(self,*a,**kw): raise asyncio.CancelledError()
    with pytest.raises(asyncio.CancelledError): asyncio.run(drain(b,Cancel(),now=10**12))
    assert b.get('a')['attempts']==0


def test_invalid_receipts_back_off_and_eventually_need_attention(tmp_path):
    b=Outbox(tmp_path); b.enqueue('a','notice','drone','discord','job')
    class Invalid(Hub):
        async def deliver_receipt(self,*a,**kw):
            return dict(local_recorded=True,external_target='other',external_delivered=['other'],external_status='delivered')
    h=Invalid()
    for i in range(5): asyncio.run(drain(b,h,now=10**12+i*400))
    r=b.get('a')
    assert r['state']=='needs_attention'
    assert r['attempts']==5
    assert r['local_recorded'] is False
    assert r['external_status']!='delivered'
