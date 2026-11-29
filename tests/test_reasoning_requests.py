"""Verify the contract at outgoing request boundaries."""
import pytest
from harness import provider_table
from tests.test_openai_provider import _provider, _ok, _complete, _FakeHTTPResponse

TOOLS = [{'name': 'f', 'input_schema': {'type': 'object'}}]


def contract(values, endpoints=None):
    return {'supported': True, 'efforts': {'values': values, 'exhaustive': True},
            'endpoints': endpoints or {}, 'source': 'test'}


def test_tools_and_model_switch_use_current_contract(monkeypatch):
    def resolve(slot, model, *args):
        assert slot == 'openai'
        return contract(['high'] if model == 'gpt-test-a' else ['low'])
    monkeypatch.setattr(provider_table, 'reasoning_for', resolve)
    p = _provider(_ok(), model='gpt-test-a')
    _complete(p, model='gpt-test-a', tools=TOOLS, thinking={'budget_tokens': 16000})
    assert p._client.last_json['reasoning_effort'] == 'high'
    with pytest.raises(ValueError):
        _complete(p, model='gpt-test-b', tools=TOOLS, thinking={'budget_tokens': 16000})


def test_contract_routes_tool_reasoning_to_responses(monkeypatch):
    monkeypatch.setattr(provider_table, 'reasoning_for', lambda *a: contract(['high'], {
        'chat_completions': {'reasoning_with_tools': False},
        'responses': {'reasoning_with_tools': True}}))
    p = _provider(_FakeHTTPResponse(200, {'output': [], 'usage': {}}), model='gpt-test-a')
    _complete(p, tools=TOOLS, thinking={'budget_tokens': 16000})
    assert p._client.last_url.endswith('/responses')
    assert p._client.last_json['reasoning'] == {'effort': 'high'}


def test_unrelated_responses_word_is_not_retry_permission():
    p = _provider(_FakeHTTPResponse(400, text='Invalid responses format in user field'), model='gpt-5-test')
    with pytest.raises(RuntimeError):
        _complete(p, tools=TOOLS, thinking={'budget_tokens': 16000})
    assert p._client.last_url.endswith('/chat/completions')


def test_unrelated_tool_responses_error_does_not_switch_endpoint():
    p = _provider(_FakeHTTPResponse(400, text='Invalid tool responses: missing tool_call_id'), model='gpt-5-test')
    with pytest.raises(RuntimeError):
        _complete(p, tools=TOOLS, thinking={'budget_tokens': 16000})
    assert p._client.last_url.endswith('/chat/completions')
    assert not p._use_responses_endpoint


def test_explicit_endpoint_denial_overrides_legacy_astra_route(monkeypatch):
    monkeypatch.setattr(provider_table, 'reasoning_for', lambda *a: contract(['high'], {
        'chat_completions': {'reasoning_with_tools': False},
        'responses': {'reasoning_with_tools': False}}))
    p = _provider(_ok(), model='gpt-6-astra')
    with pytest.raises(RuntimeError, match='endpoint|reasoning'):
        _complete(p, tools=TOOLS, thinking={'budget_tokens': 16000})
    assert p._client.last_url is None


def test_reasoning_tool_responses_validation_error_is_not_routing_permission():
    p = _provider(_FakeHTTPResponse(400, text='Invalid reasoning tool responses: missing tool_call_id'), model='gpt-5-test')
    with pytest.raises(RuntimeError):
        _complete(p, tools=TOOLS, thinking={'budget_tokens': 16000})
    assert p._client.last_url.endswith('/chat/completions')
    assert not p._use_responses_endpoint


def test_reasoning_tool_denial_does_not_block_turn_without_reasoning(monkeypatch):
    monkeypatch.setattr(provider_table, 'reasoning_for', lambda *a: contract(['high'], {
        'chat_completions': {'reasoning_with_tools': False},
        'responses': {'reasoning_with_tools': False}}))
    p = _provider(_FakeHTTPResponse(200, {'output': [], 'usage': {}}), model='gpt-6-astra')
    _complete(p, tools=TOOLS, thinking=None)
    assert p._client.last_url is not None
    assert 'reasoning' not in p._client.last_json
    assert 'reasoning_effort' not in p._client.last_json


@pytest.mark.parametrize('chat', [True, False, None])
@pytest.mark.parametrize('responses', [True, False, None])
@pytest.mark.parametrize('legacy', [True, False])
def test_endpoint_permission_matrix(monkeypatch, chat, responses, legacy):
    monkeypatch.setattr(provider_table, 'reasoning_for', lambda *a: contract(['high'], {
        'chat_completions': {'reasoning_with_tools': chat},
        'responses': {'reasoning_with_tools': responses}}))
    p = _provider(_ok(), model='gpt-6-astra' if legacy else 'gpt-5-test')
    if chat is False and responses is not True:
        with pytest.raises(RuntimeError):
            _complete(p, tools=TOOLS, thinking={'budget_tokens': 16000})
        assert p._client.last_url is None
        return
    _complete(p, tools=TOOLS, thinking={'budget_tokens': 16000})
    expected_responses = chat is False or (legacy and responses is not False)
    assert p._client.last_url.endswith('/responses' if expected_responses else '/chat/completions')


@pytest.mark.parametrize('supported', [True, False])
def test_explicit_contract_overrides_compatible_endpoint_family_gate(monkeypatch, supported):
    c = contract(['high'])
    c['supported'] = supported
    monkeypatch.setattr(provider_table, 'reasoning_for', lambda *a: c)
    p = _provider(_ok(), model='other-model', base_url='https://example.invalid/v1')
    if not supported:
        with pytest.raises(ValueError):
            _complete(p, tools=TOOLS, thinking={'budget_tokens': 16000})
        assert p._client.last_url is None
    else:
        _complete(p, tools=TOOLS, thinking={'budget_tokens': 16000})
        assert p._client.last_json['reasoning_effort'] == 'high'


def test_attested_compatible_endpoint_routes_before_send(monkeypatch):
    monkeypatch.setattr(provider_table, 'reasoning_for', lambda *a: contract(['high'], {
        'chat_completions': {'reasoning_with_tools': False},
        'responses': {'reasoning_with_tools': True}}))
    p = _provider(_FakeHTTPResponse(200, {'output': [], 'usage': {}}),
                  model='other-model', base_url='https://example.invalid/v1')
    _complete(p, tools=TOOLS, thinking={'budget_tokens': 16000})
    assert p._client.last_url.endswith('/responses')
    assert p._client.last_json['reasoning']['effort'] == 'high'
