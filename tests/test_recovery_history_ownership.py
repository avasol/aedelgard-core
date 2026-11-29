"""Structural guard for recovery's asynchronous history boundary."""
from pathlib import Path

def test_recovery_history_checks_owner_before_painting():
    text=(Path(__file__).resolve().parents[1]/'tower/templates/chat.html').read_text()
    recovery=text.split('function recoverOrReconnectStream(){',1)[1]
    history=recovery.split("fetch('/api/history?channel=tower')",1)[1]
    callback=history.split('.then(function(h){',1)[1].split('var msgs=',1)[0]
    assert 'if(!streamCurrent(turnId,failedSource,failedGeneration)) return;' in callback

def test_recovery_catches_check_owner_before_painting():
    text=(Path(__file__).resolve().parents[1]/'tower/templates/chat.html').read_text()
    recovery=text.split('function recoverOrReconnectStream(){',1)[1].split('        es.onerror=function(){',1)[0]
    catches=recovery.split('}).catch(function(){')[1:]
    assert len(catches)==2
    for callback in catches:
        before_paint=callback.split('finalEl.innerHTML=',1)[0]
        assert 'if(!streamCurrent(turnId,failedSource,failedGeneration)) return;' in before_paint

def test_send_finalizer_is_not_unconditionally_scheduled():
    text=(Path(__file__).resolve().parents[1]/'tower/templates/chat.html').read_text()
    send=text.split('var sendGen=sendGeneration;',1)[1].split('// ── cache & context',1)[0]
    assert '.then(finish)' not in send
    assert 'streamSuperseded(turnId,' in send

def test_recall_registers_stream_and_advances_generation():
    text=(Path(__file__).resolve().parents[1]/'tower/templates/chat.html').read_text()
    recall=text.split('async function _switchCorridor(',1)[1].split('function _initChartOvl',1)[0]
    assert 'sendGeneration++' in recall.split("fetch('/api/chat/send'",1)[0]
    assert 'registerTurnStream(turn, es)' in recall
    assert 'streamCurrent(turn,' in recall

def test_blocking_fallback_cannot_unconditionally_finalize():
    text=(Path(__file__).resolve().parents[1]/'tower/templates/chat.html').read_text()
    fallback=text.split('function fallbackBlocking(){',1)[1].split('sendGeneration++;',1)[0]
    assert '.then(finish)' not in fallback
    assert 'sendGen!==sendGeneration' in fallback


def test_send_post_response_checks_generation_before_adoption():
    text=(Path(__file__).resolve().parents[1]/'tower/templates/chat.html').read_text()
    send=text.split('var sendGen=sendGeneration;',1)[1]
    callback=send.split('.then(function(res){',1)[1].split('var turnId=',1)[0]
    assert 'sendGen!==sendGeneration' in callback

def test_fallback_checks_generation_before_network_and_auth_timer():
    text=(Path(__file__).resolve().parents[1]/'tower/templates/chat.html').read_text()
    fallback=text.split('function fallbackBlocking(){',1)[1].split('sendGeneration++;',1)[0]
    assert 'sendGen!==sendGeneration' in fallback.split("fetch('/api/chat'",1)[0]
    timer=fallback.split('setTimeout(function(){',1)[1].split('window.location',1)[0]
    assert 'sendGen!==sendGeneration' in timer


def test_send_stream_auth_timer_checks_generation_before_navigation():
    text=(Path(__file__).resolve().parents[1]/'tower/templates/chat.html').read_text()
    send=text.split('var sendGen=sendGeneration;',1)[1]
    auth=send.split('if(ev.terminal_auth){',1)[1]
    timer=auth.split('setTimeout(function(){',1)[1].split('window.location',1)[0]
    assert 'sendGen!==sendGeneration' in timer
