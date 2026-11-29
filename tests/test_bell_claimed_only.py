import asyncio
import os
from harness.scheduler import Scheduler
from tests.test_drone_bell import _write_marker
from tests.test_drone_service import setup


def test_only_successfully_claimed_markers_enter_prompt(setup,monkeypatch):
    data,_=setup(); _write_marker(data,'owned'); _write_marker(data,'lost')
    original=os.replace
    def replace(src,dst):
        if str(src).endswith('/done/lost.json') and '/inflight/' in str(dst):
            raise FileNotFoundError('claimed elsewhere')
        return original(src,dst)
    monkeypatch.setattr(os,'replace',replace)
    calls=[]
    class S:
        async def _send_agent_message(self,prompt,channel_id): calls.append(prompt); return True
    asyncio.run(Scheduler._drone_bell_loop(S(),first_delay=0,interval=0,max_ticks=1))
    assert len(calls)==1 and 'owned' in calls[0]
    assert 'lost' not in calls[0]
