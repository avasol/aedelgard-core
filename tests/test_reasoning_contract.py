"""Shared consumer policy: unknown is not unsupported; no silent downgrade."""
import pytest


def api():
    from harness import reasoning_contract
    return reasoning_contract


def row(values, exhaustive=True, supported=True):
    return {'reasoning_capabilities': {'supported': supported,
            'efforts': {'values': values, 'exhaustive': exhaustive},
            'endpoints': {}, 'source': 'litellm'}}


def test_exhaustive_efforts_drive_picker_and_validation():
    c = api().normalize(row(['low', 'medium', 'high', 'xhigh']))
    assert api().options(c) == ['low', 'medium', 'high', 'xhigh']
    assert api().validate_effort(c, 'high') == 'high'
    for bad in ('none', 'max'):
        with pytest.raises(ValueError):
            api().validate_effort(c, bad)


def test_partial_evidence_does_not_become_exhaustive():
    c = api().normalize(row(['xhigh'], exhaustive=False))
    assert c['efforts']['exhaustive'] is False
    assert api().validate_effort(c, 'medium') == 'medium'
    assert 'none' not in api().options(c)
    assert 'max' not in api().options(c)


def test_unknown_defaults_to_omission_not_none():
    c = api().normalize({})
    assert c['supported'] is None
    assert api().validate_effort(c, None) is None
    assert api().options(c) == ['low', 'medium', 'high']


def test_explicit_unsupported_refuses_requested_reasoning():
    c = api().normalize(row([], supported=False))
    assert api().options(c) == []
    with pytest.raises(ValueError):
        api().validate_effort(c, 'high')


def test_legacy_positive_flags_are_partial_only():
    c = api().normalize({'cost_ladder': {'effort_supported': ['xhigh'], 'supports_reasoning': True}})
    assert c['supported'] is True
    assert c['efforts'] == {'values': ['xhigh'], 'exhaustive': False}


def test_normalize_rejects_raw_endpoint_list():
    r = row(['high'])
    r['reasoning_capabilities']['endpoints'] = ['/v1/responses']
    assert api().normalize(r)['endpoints'] == {}


def test_every_picker_option_is_valid_for_runtime():
    c = api().normalize(row(['low', 'future-effort']))
    assert api().options(c) == ['low']
    for effort in api().options(c):
        assert api().validate_effort(c, effort) == effort


@pytest.mark.parametrize('flag', ['false', 'true', 1, [], {}])
def test_malformed_legacy_support_is_not_positive_evidence(flag):
    c = api().normalize({'cost_ladder': {'supports_reasoning': flag}})
    assert c['supported'] is None
