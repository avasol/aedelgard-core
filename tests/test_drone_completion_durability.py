"""A failed verdict write must not erase the watchdog's recovery record."""
from unittest.mock import patch

import pytest

from harness import drone_service as ds
from tests.test_drone_service import setup  # noqa: F401


@pytest.mark.parametrize('outcome', ['pass', 'error', 'refused'])
def test_missing_marker_preserves_ledger_for_recovery(setup, outcome):
    data, _ = setup()
    job = {'id': 'durabilitytest', 'source': 'openai'}
    ds._write_running_ledger(job['id'], 'm1', 'durability regression')
    ds._running[job['id']] = True
    run_kwargs = {'return_value': {'verdict': 'pass'}}
    if outcome == 'error':
        run_kwargs = {'side_effect': RuntimeError('worker failed')}
    elif outcome == 'refused':
        run_kwargs = {'side_effect': ds.drone_room.DroneRefusal('refused')}
    with patch.object(ds.drone_room, 'run_job', **run_kwargs), \
         patch.object(ds, '_catalogue_row', return_value=None), \
         patch.object(ds, '_write_marker', side_effect=OSError('disk unavailable')):
        try:
            ds._run_background(job, None, None, None, 'm1')
        except OSError:
            pass  # Durable recovery must work even if the worker exits exceptionally.
    assert job['id'] not in ds._running
    assert (data / 'drone' / 'running' / 'durabilitytest.json').is_file()
    assert ds.sweep_lost_jobs() == ['durabilitytest']
    assert (data / 'drone' / 'done' / 'durabilitytest.json').is_file()
    assert not (data / 'drone' / 'running' / 'durabilitytest.json').exists()
    assert ds.sweep_lost_jobs() == []


def test_successful_marker_clears_ledger(setup):
    data, _ = setup()
    job = {'id': 'durabilityok', 'source': 'openai'}
    ds._write_running_ledger(job['id'], 'm1', 'normal completion')
    ds._running[job['id']] = True
    with patch.object(ds.drone_room, 'run_job', return_value={'verdict': 'pass'}), \
         patch.object(ds, '_catalogue_row', return_value=None):
        ds._run_background(job, None, None, None, 'm1')
    assert (data / 'drone' / 'done' / 'durabilityok.json').is_file()
    assert not (data / 'drone' / 'running' / 'durabilityok.json').exists()
    assert ds.sweep_lost_jobs() == []
