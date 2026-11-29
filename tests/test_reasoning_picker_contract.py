"""Picker API must expose the same normalized contract as request validation."""
from tests import test_honest_dial as fixtures
from harness.reasoning_contract import normalize, options, validate_effort


def test_picker_uses_canonical_contract_not_stale_legacy_enum(monkeypatch, tmp_path):
    monkeypatch.setenv('AEDELGARD_DOTENV', str(tmp_path / '.env'))
    row = {'id': 'gpt-contract-test', 'provider': 'openai', 'status': 'active',
           'reasoning_effort': ['none', 'max'],
           'reasoning_capabilities': {'supported': True, 'efforts': {
               'values': ['low', 'medium', 'high', 'xhigh'], 'exhaustive': True},
               'endpoints': {}, 'source': 'litellm'}}
    monkeypatch.setattr(fixtures, '_CATALOGUE', {'models': [row]})
    client = fixtures._client(fixtures._agent())
    rows = client.get('/api/model').get_json()['models']
    actual = next(r for r in rows if r['id'] == row['id'])
    expected = normalize(row)
    assert actual['reasoning_capabilities'] == expected
    assert actual['reasoning_effort'] == options(expected)
    for effort in actual['reasoning_effort']:
        assert validate_effort(expected, effort) == effort
