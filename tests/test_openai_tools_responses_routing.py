"""Acceptance tests: OpenAI reasoning models with tools go to /v1/responses.

Spec: docs/SPEC_openai_tools_routing.md. These tests are the contract; they
are protected and must not be edited to make an implementation pass.
"""
import pytest

from harness import provider_table
from harness.reasoning_contract import normalize
from tests.test_openai_provider import _provider, _complete, _FakeHTTPResponse

TOOLS = [{'name': 'f', 'description': 'x',
          'input_schema': {'type': 'object', 'properties': {}}}]

# One payload both response parsers can read, so the URL is the only variable.
BOTH = {
    'choices': [{'message': {'content': 'ok'}, 'finish_reason': 'stop'}],
    'output': [],
    'usage': {'prompt_tokens': 10, 'completion_tokens': 3},
}

NEEDS_RESPONSES = ['gpt-6-sol', 'gpt-6.1-sol', 'gpt-6.1-terra',
                   'gpt-5.6-terra', 'gpt-6-luna', 'gpt-6-astra']


def _ok_both():
    return _FakeHTTPResponse(200, BOTH)


def _unknown(*a, **k):
    return normalize({})


def _ladder(*a, **k):
    # What the catalogue carries today for these models: supported, partial
    # effort evidence, and NO endpoint evidence.
    return {'supported': True,
            'efforts': {'values': ['none', 'xhigh', 'max'], 'exhaustive': False},
            'endpoints': {}, 'source': 'legacy:cost_ladder'}


def _with_contract(monkeypatch, fn):
    monkeypatch.setattr(provider_table, 'reasoning_for', fn)


def _ep(chat, responses):
    return {'supported': True,
            'efforts': {'values': ['low'], 'exhaustive': False},
            'endpoints': {'chat_completions': {'reasoning_with_tools': chat},
                          'responses': {'reasoning_with_tools': responses}},
            'source': 'test'}


@pytest.mark.parametrize('contract_fn', [_unknown, _ladder], ids=['unknown', 'ladder'])
@pytest.mark.parametrize('thinking', [{'budget_tokens': 2048}, None],
                         ids=['thinking-on', 'thinking-off'])
@pytest.mark.parametrize('model', NEEDS_RESPONSES)
def test_tools_go_to_responses_for_shipped_families(monkeypatch, model, thinking, contract_fn):
    _with_contract(monkeypatch, contract_fn)
    p = _provider(_ok_both(), model=model)
    _complete(p, model=model, tools=TOOLS, thinking=thinking)
    assert p._client.last_url.endswith('/responses')
    assert p._client.last_json.get('tools'), 'function tools must ride the responses body'


@pytest.mark.parametrize('model', NEEDS_RESPONSES)
def test_no_tools_stays_on_chat_completions(monkeypatch, model):
    if model == 'gpt-6-astra':
        pytest.skip('astra keeps its legacy route regardless of tools')
    _with_contract(monkeypatch, _unknown)
    p = _provider(_ok_both(), model=model)
    _complete(p, model=model, tools=[], thinking=None)
    assert p._client.last_url.endswith('/chat/completions')


@pytest.mark.parametrize('model', ['gpt-6-sol', 'gpt-6.1-terra', 'gpt-6-luna'])
def test_compatible_endpoint_is_never_rerouted(monkeypatch, model):
    _with_contract(monkeypatch, _unknown)
    p = _provider(_ok_both(), model=model, base_url='https://example.invalid/v1')
    _complete(p, model=model, tools=TOOLS, thinking=None)
    assert p._client.last_url.endswith('/chat/completions')


def test_explicit_denial_of_responses_beats_the_builtin_rule(monkeypatch):
    _with_contract(monkeypatch, lambda *a, **k: _ep(None, False))
    p = _provider(_ok_both(), model='gpt-6-sol')
    _complete(p, model='gpt-6-sol', tools=TOOLS, thinking=None)
    assert p._client.last_url.endswith('/chat/completions')


def test_both_dialects_denied_refuses_before_sending(monkeypatch):
    _with_contract(monkeypatch, lambda *a, **k: _ep(False, False))
    p = _provider(_ok_both(), model='gpt-6-sol')
    with pytest.raises(RuntimeError):
        _complete(p, model='gpt-6-sol', tools=TOOLS, thinking={'budget_tokens': 2048})
    assert p._client.last_url is None


@pytest.mark.parametrize('model', ['gpt-5-test', 'gpt-5.6-unknown', 'gpt-6-sol-mini',
                                   'o3-mini', 'gpt-4o'])
def test_ids_outside_the_families_keep_todays_routing(monkeypatch, model):
    _with_contract(monkeypatch, _unknown)
    p = _provider(_ok_both(), model=model)
    _complete(p, model=model, tools=TOOLS, thinking=None)
    assert p._client.last_url.endswith('/chat/completions')


def test_route_is_not_learned_from_an_error_and_state_is_untouched(monkeypatch):
    _with_contract(monkeypatch, _unknown)
    p = _provider(_ok_both(), model='gpt-6-sol')
    _complete(p, model='gpt-6-sol', tools=TOOLS, thinking={'budget_tokens': 2048})
    assert not p._use_responses_endpoint


def test_effort_rides_responses_only_when_requested(monkeypatch):
    _with_contract(monkeypatch, _unknown)
    p = _provider(_ok_both(), model='gpt-6-sol')
    _complete(p, model='gpt-6-sol', tools=TOOLS, thinking={'budget_tokens': 2048})
    assert p._client.last_json['reasoning']['effort'] == 'low'
    p2 = _provider(_ok_both(), model='gpt-6-sol')
    _complete(p2, model='gpt-6-sol', tools=TOOLS, thinking=None)
    assert p2._client.last_url.endswith('/responses')
    assert (p2._client.last_json.get('reasoning') or {}).get('effort') is None


def test_case_is_irrelevant(monkeypatch):
    _with_contract(monkeypatch, _unknown)
    p = _provider(_ok_both(), model='GPT-6-Sol')
    _complete(p, model='GPT-6-Sol', tools=TOOLS, thinking=None)
    assert p._client.last_url.endswith('/responses')
