"""Explicit conversations must never silently use a transport's default room."""
import asyncio
import pytest
from harness.channels import ChannelHub
from tests.test_channels_hub import FakeJournal, FakeChannel

class Addressed(FakeChannel):
    def __init__(self): super().__init__('test'); self.addressed=[]
    async def deliver_to(self, text, conversation):
        self.addressed.append((text,conversation)); return True

def test_bound_conversation_reaches_only_addressed_method_and_journal():
    j=FakeJournal(); h=ChannelHub(lambda:j); c=Addressed();h.register(c)
    r=asyncio.run(h.deliver_receipt('notice',target='test',conversation='room-a',presented=False))
    assert c.addressed==[('notice','room-a')] and c.sent==[]
    assert j.items[0]['channel']=='room-a'
    assert r['external_status']=='delivered'

def test_legacy_transport_cannot_fallback_for_explicit_conversation():
    j=FakeJournal();h=ChannelHub(lambda:j);c=FakeChannel('test');h.register(c)
    r=asyncio.run(h.deliver_receipt('notice',target='test',conversation='room-a'))
    assert r['external_status']=='failed' and c.sent==[]
    assert j.items[0]['channel']=='room-a'

def test_scoped_local_only_never_sends_externally():
    j=FakeJournal();h=ChannelHub(lambda:j);c=Addressed();h.register(c)
    r=asyncio.run(h.deliver_receipt('notice',target=None,conversation='room-a'))
    assert r['external_status']=='not_configured' and not c.addressed and not c.sent
    assert j.items[0]['channel']=='room-a'

@pytest.mark.parametrize('conversation',[None,'',True,[],{}])
def test_invalid_explicit_conversation_has_no_side_effects(conversation):
    j=FakeJournal();h=ChannelHub(lambda:j)
    with pytest.raises(ValueError):
        asyncio.run(h.deliver_receipt('notice',target=None,conversation=conversation))
    assert j.items==[]

def test_scoped_conversation_requires_explicit_transport_binding():
    j=FakeJournal();h=ChannelHub(lambda:j);c=Addressed();h.register(c)
    with pytest.raises(ValueError):
        asyncio.run(h.deliver_receipt('notice',conversation='room-a'))
    assert not j.items and not c.sent and not c.addressed
