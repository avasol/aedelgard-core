"""Resolve reasoning against actual model/provider, never a prior selection."""
import json
from harness import provider_table as pt


def put(tmp_path, models):
    (tmp_path / 'aedelsten-catalogue.json').write_text(json.dumps({'models': models}))
    return tmp_path / '.env'


def row(provider, model, values):
    return {'provider': provider, 'id': model, 'reasoning_capabilities': {
        'supported': True, 'efforts': {'values': values, 'exhaustive': True},
        'source': 'litellm', 'endpoints': {}}}


def test_provider_and_actual_model_both_select_contract(tmp_path):
    env = put(tmp_path, [row('other', 'm1', ['max']), row('openai', 'm1', ['low']),
                         row('openai', 'm2', ['high'])])
    assert pt.reasoning_for('openai', 'm1', env)['efforts']['values'] == ['low']
    assert pt.reasoning_for('openai', 'm2', env)['efforts']['values'] == ['high']
    assert pt.reasoning_for('openai', 'missing', env)['supported'] is None


def test_catalogue_replacement_does_not_retain_stale_contract(tmp_path):
    env = put(tmp_path, [row('openai', 'm1', ['low'])])
    assert pt.reasoning_for('openai', 'm1', env)['supported'] is True
    put(tmp_path, [])
    assert pt.reasoning_for('openai', 'm1', env)['supported'] is None


def test_missing_or_malformed_cache_is_unknown(tmp_path):
    env = tmp_path / '.env'
    assert pt.reasoning_for('openai', 'm1', env)['supported'] is None
    (tmp_path / 'aedelsten-catalogue.json').write_text('broken')
    assert pt.reasoning_for('openai', 'm1', env)['supported'] is None
