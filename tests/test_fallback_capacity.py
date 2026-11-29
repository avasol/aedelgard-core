import asyncio
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from harness.agent import GaladrielAgent
from harness.providers import FallbackProvider, _Rung

def bare(capacity):
    a=object.__new__(GaladrielAgent)
    a.capacity_resolver=lambda m,p: capacity
    a.context_window=100000
    a.history_token_budget=70000
    a._archive_trim_slice=Mock()
    # bare() bypasses __init__; carry the per-channel state the real object has.
    a._fallback_archive_stage={}
    a._fallback_archived={}
    return a

def test_trim_preserves_original_and_archives():
    a=bare(20000)
    history=[{'role':'user','content':'x'*90000},{'role':'assistant','content':'old'}, {'role':'user','content':'current'}]
    result=a._prepare_fallback_history(SimpleNamespace(name='local'),'tiny',history,system=[],tools=[],max_tokens=1000,channel_id='test')
    assert result==history[2:]
    assert len(history)==3
    # EXTENDED FOR I-017, NEVER WEAKENED: the slice is archived with the same
    # arguments — but the prepare step only STAGES it. The write belongs to the
    # call that lands, so one prefix cannot be archived once per API call.
    a._archive_trim_slice.assert_not_called()
    a._flush_fallback_archive('test')
    a._archive_trim_slice.assert_called_once_with(history[:2],'test')
    assert a.context_window==100000
    assert a.history_token_budget==70000

def test_fixed_prompt_refuses_before_dispatch():
    a=bare(1000)
    with pytest.raises(ValueError):
        a._prepare_fallback_history(SimpleNamespace(name='local'),'tiny',[{'role':'user','content':'hi'}],system=[],tools=[],max_tokens=2000,channel_id='x')
    a._archive_trim_slice.assert_not_called()

def test_each_rung_prepared_before_send():
    seen=[]
    class P:
        name='local'
        async def complete(self,**kw):
            seen.append(kw['messages'])
            if len(seen)==1: raise ConnectionError('down')
            return 'ok'
    f=FallbackProvider([_Rung('a',P,'a'),_Rung('b',P,'b')])
    def prepare(p,m,h): return [{'role':'user','content':m}]
    result=asyncio.run(f.complete(model='a',max_tokens=10,system=[],tools=[],messages=[],prepare_request=prepare))
    assert result=='ok'
    assert [h[0]['content'] for h in seen]==['a','b']

@pytest.mark.parametrize('successful',[True,False])
def test_agent_capacity_tracks_success_not_attempt(successful):
    a=bare(20000)
    class Down:
        name='local'
        async def complete(self,**kw): raise ConnectionError('down')
    class Up:
        name='local'
        async def complete(self,**kw): return 'answer'
    f=FallbackProvider([_Rung('primary',Down,'big'),_Rung('secondary',Up if successful else Down,'small')])
    h=[{'role':'user','content':'hi'}]
    def prepare(p,m,h):
        return a._prepare_fallback_history(p,m,h,system=[],tools=[],max_tokens=1000,channel_id='test')
    async def run():
        return await f.complete(model='big',max_tokens=1000,system=[],tools=[],messages=h,
                                prepare_request=prepare,on_success=a._record_fallback_capacity)
    if successful:
        assert asyncio.run(run())=='answer'
        assert a.context_window==20000
        assert a.history_token_budget==14000
    else:
        with pytest.raises(ConnectionError): asyncio.run(run())
        assert a.context_window==100000
        assert a.history_token_budget==70000

def test_primary_recovery_updates_capacity():
    a=bare(20000)
    a.capacity_resolver=lambda m,p:100000 if m=='primary' else 20000
    class Up:
        name='local'
        async def complete(self,**kw):return 'ok'
    f=FallbackProvider([_Rung('primary',Up,'primary'),_Rung('secondary',Up,'secondary')],retry_primary_s=0)
    f._active=1;f._demoted_at=0
    asyncio.run(f.complete(model='primary',max_tokens=10,system=[],tools=[],messages=[],on_success=a._record_fallback_capacity))
    assert f._active==0
    assert a.context_window==100000

def test_single_turn_cascade_exceeding_soft_budget_uses_hard_ceiling():
    # I-048(a): soft budget is capped at 150,000 tokens, but capacity is 250,000.
    # When the active turn's tool cascade exceeds 150,000 tokens yet fits within
    # capacity - fixed - 1024, _prepare_fallback_history must keep the active
    # turn intact instead of scanning past the last plain user message and raising.
    a=bare(250000)
    prior=[{'role':'user','content':'earlier question'},{'role':'assistant','content':'earlier answer'}]
    active_user={'role':'user','content':'run the full verification'}
    tool_steps=[]
    for i in range(8):
        tool_steps.append({'role':'assistant','content':[{'type':'tool_use','id':f't{i}','name':'run_shell','input':{'command':'pytest'}}]})
        tool_steps.append({'role':'user','content':[{'type':'tool_result','tool_use_id':f't{i}','content':'x'*80000}]})
    history=prior+[active_user]+tool_steps
    result=a._prepare_fallback_history(SimpleNamespace(name='local'),'big',history,system=[],tools=[],max_tokens=1000,channel_id='test')
    assert result==[active_user]+tool_steps
    a._flush_fallback_archive('test')
    a._archive_trim_slice.assert_called_once_with(prior,'test')

def test_single_turn_cascade_exceeding_hard_ceiling_elides_oldest_tool_pairs():
    # I-048(b): when the active turn's tool cascade exceeds even capacity - fixed - 1024,
    # _prepare_fallback_history preserves the active turn's plain user message and
    # elides the oldest complete (assistant tool_use, user tool_result) pairs so
    # the newest pairs fit without splitting a tool exchange.
    a=bare(20000)
    prior=[{'role':'user','content':'old'},{'role':'assistant','content':'old reply'}]
    active_user={'role':'user','content':'start long cascade'}
    pairs=[]
    for i in range(4):
        pairs.append({'role':'assistant','content':[{'type':'tool_use','id':f'c{i}','name':'run_shell','input':{'command':f'step {i}'}}]})
        pairs.append({'role':'user','content':[{'type':'tool_result','tool_use_id':f'c{i}','content':f'step-{i}:'+'y'*28000}]})
    history=prior+[active_user]+pairs
    result=a._prepare_fallback_history(SimpleNamespace(name='local'),'small',history,system=[],tools=[],max_tokens=1000,channel_id='test')
    assert result[0]==active_user
    assert result[1]['role']=='assistant'
    assert result[1:]==pairs[4:]
    a._flush_fallback_archive('test')
    a._archive_trim_slice.assert_called_once_with(prior,'test')
