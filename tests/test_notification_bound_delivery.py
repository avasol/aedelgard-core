import asyncio
from harness.channels import ChannelHub
from tests.test_channels_hub import FakeJournal, FakeChannel


def test_bound_delivery_never_falls_back():
    j=FakeJournal(); h=ChannelHub(lambda:j); other=FakeChannel('other'); h.register(other)
    r=asyncio.run(h.deliver_receipt('private',target='original'))
    assert other.sent==[]
    assert r['external_target']=='original' and r['external_status']=='failed'
    assert r['local_recorded'] is True


def test_explicit_local_only_remains_local():
    j=FakeJournal(); h=ChannelHub(lambda:j); ch=FakeChannel('test'); h.register(ch)
    r=asyncio.run(h.deliver_receipt('local',target=None))
    assert ch.sent==[] and r['external_status']=='not_configured'


def test_explicit_target_and_legacy_default():
    j=FakeJournal(); h=ChannelHub(lambda:j); ch=FakeChannel('test'); h.register(ch)
    r=asyncio.run(h.deliver_receipt('bound',target='test'))
    assert r['external_delivered']==['test']
    assert asyncio.run(h.deliver('legacy'))==['test']
    assert len(ch.sent)==2
