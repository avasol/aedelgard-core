"""Activity polling reads only synchronized memory, never full drone state."""
from unittest.mock import patch
from harness import drone_service as ds
from tests.test_drone_service import setup
from tests.test_activity_glow import _mock_agent
from tower.app import create_tower


def test_poll_does_not_call_expensive_state(monkeypatch):
    client = create_tower(agent=_mock_agent(), scheduler=None).test_client()
    def forbidden(*a, **kw):
        raise AssertionError('expensive activity poll')
    monkeypatch.setattr(ds, 'state', forbidden)
    monkeypatch.setattr(ds, '_store', forbidden)
    monkeypatch.setattr(ds, '_sandbox', forbidden)
    monkeypatch.setattr(ds, '_waiting_count', forbidden)
    with patch.object(ds, 'activity_snapshot', return_value={'running': 2, 'waiting': 3}) as snapshot:
        body = client.get('/api/activity').get_json()
        assert {k: body[k] for k in ('brain_busy', 'drone_running', 'drone_waiting')} == {
            'brain_busy': False, 'drone_running': 2, 'drone_waiting': 3}
        # N3c: next_action rides the same poll (projection is memory-only).
        assert {'brain_busy', 'drone_running', 'drone_waiting', 'next_action'} <= set(body)
        snapshot.assert_called_once()


def test_marker_and_delivery_update_snapshot(setup, monkeypatch):
    data, _ = setup()
    ds._write_marker('snaptest', 'm1', {}, 'done', verdict='pass')
    assert ds.activity_snapshot()['waiting'] == 1
    monkeypatch.setattr(ds, '_waiting_count', lambda: (_ for _ in ()).throw(AssertionError('disk scan')))
    assert ds.activity_snapshot()['waiting'] == 1
    ds.mark_delivered('snaptest')
    assert ds.activity_snapshot()['waiting'] == 0
    ds.mark_delivered('snaptest')
    assert ds.activity_snapshot()['waiting'] == 0


def test_marker_publication_and_snapshot_are_atomic_for_delivery(setup, monkeypatch):
    import threading
    data, _ = setup()
    published = threading.Event()
    delivery_started = threading.Event()
    original = ds.os.replace
    def replace(src, dst):
        original(src, dst)
        if str(dst).endswith('race.json'):
            published.set()
            assert delivery_started.wait(2)
    monkeypatch.setattr(ds.os, 'replace', replace)
    def deliver():
        assert published.wait(2)
        delivery_started.set()
        ds.mark_delivered('race')
    thread = threading.Thread(target=deliver)
    thread.start()
    ds._write_marker('race', 'm1', {}, 'done', verdict='pass')
    thread.join(2)
    assert not thread.is_alive()
    assert ds.activity_snapshot()['waiting'] == 0


def test_reseed_does_not_erase_concurrent_publication(setup, monkeypatch):
    import threading
    data, _ = setup()
    done = data / 'drone' / 'done'
    done.mkdir(parents=True, exist_ok=True)
    scanned = threading.Event()
    resume = threading.Event()
    written = threading.Event()
    original = ds.os.listdir
    def listdir(path):
        names = original(path)
        if str(path) == str(done):
            scanned.set()
            assert resume.wait(3)
        return names
    monkeypatch.setattr(ds.os, 'listdir', listdir)
    seed = threading.Thread(target=ds._seed_waiting)
    seed.start()
    assert scanned.wait(2)
    def publish():
        ds._write_marker('duringseed', 'm1', {}, 'done', verdict='pass')
        written.set()
    writer = threading.Thread(target=publish)
    writer.start()
    try:
        written.wait(0.3)  # unlocked candidate publishes before stale set swap
    finally:
        resume.set()
    seed.join(3)
    writer.join(3)
    assert not seed.is_alive() and not writer.is_alive()
    assert written.is_set()
    assert ds.activity_snapshot()['waiting'] == 1
