"""Wake reconciles server turns and owns exactly one chat EventSource."""
import json
from pathlib import Path
import pytest
from jinja2 import Template

import _assets

sync_playwright = pytest.importorskip('playwright.sync_api').sync_playwright


def test_wake_discovers_repairs_and_closes_stream():
    html = Template((Path(__file__).resolve().parents[1] / 'tower/templates/chat.html').read_text()).render(body_version='t', shell_version='')
    active = {'alive': False}
    def route(r):
        path = r.request.url.split('http://body.test')[-1].split('?')[0]
        if _assets.serve(r, path):
            return
        if path == '/':
            return r.fulfill(content_type='text/html', body=html)
        payload = active if path == '/api/chat/active' else {'history': []} if path == '/api/history' else {}
        return r.fulfill(content_type='application/json', body=json.dumps(payload))
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=['--no-sandbox'])
        try:
            page = browser.new_page()
            page.add_init_script('''window.streams=[]; window.EventSource=class {
              constructor(url){this.url=url;this.readyState=1;streams.push(this);}
              close(){this.readyState=2;}
            }; EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;''')
            page.route('**/*', route)
            page.goto('http://body.test/')
            page.wait_for_timeout(250)
            active.update(alive=True, turn_id='wake-a')
            page.evaluate("window.dispatchEvent(new Event('online'))")
            page.wait_for_function("streams.filter(s=>s.url.includes('/api/chat/events')).length===1")
            page.evaluate("window.dispatchEvent(new Event('online'));window.dispatchEvent(new Event('online'))")
            page.wait_for_timeout(200)
            assert page.evaluate("streams.filter(s=>s.url.includes('/api/chat/events')).length") == 1
            page.evaluate("streams.find(s=>s.url.includes('/api/chat/events')).readyState=2;window.dispatchEvent(new Event('online'))")
            page.wait_for_function("streams.filter(s=>s.url.includes('/api/chat/events')).length===2")
            page.evaluate("streams.filter(s=>s.url.includes('/api/chat/events'))[0].onerror({})")
            assert page.evaluate("streams.filter(s=>s.url.includes('/api/chat/events')).at(-1).readyState") != 2
            page.evaluate("streams.filter(s=>s.url.includes('/api/chat/events')).at(-1).onmessage({data:JSON.stringify({type:'done',text:'Recovered final reply'})})")
            page.wait_for_function("document.body.innerText.includes('Recovered final reply')")
            active.update(alive=False)
            page.evaluate("window.dispatchEvent(new Event('online'))")
            page.wait_for_function("streams.filter(s=>s.url.includes('/api/chat/events')).every(s=>s.readyState===2)")
        finally:
            browser.close()


def test_wake_does_not_duplicate_a_send_stream():
    html = Template((Path(__file__).resolve().parents[1] / 'tower/templates/chat.html').read_text()).render(body_version='t', shell_version='')
    active = {'alive': False}
    def route(r):
        path = r.request.url.split('http://body.test')[-1].split('?')[0]
        if _assets.serve(r, path):
            return
        if path == '/':
            return r.fulfill(content_type='text/html', body=html)
        if path == '/api/chat/send':
            active.update(alive=True, turn_id='sent-a')
            payload = {'turn_id': 'sent-a'}
        else:
            payload = active if path == '/api/chat/active' else {'history': []} if path == '/api/history' else {}
        return r.fulfill(content_type='application/json', body=json.dumps(payload))
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=['--no-sandbox'])
        try:
            page = browser.new_page()
            page.add_init_script('''window.streams=[]; window.EventSource=class {
              constructor(url){this.url=url;this.readyState=1;streams.push(this);}
              close(){this.readyState=2;}
            }; EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;''')
            page.route('**/*', route)
            page.goto('http://body.test/')
            page.wait_for_timeout(250)
            page.locator('#input').fill('hello')
            page.locator('#send').click()
            page.wait_for_function("streams.filter(s=>s.url.includes('/api/chat/events')).length===1")
            page.evaluate("window.dispatchEvent(new Event('online'))")
            page.wait_for_timeout(400)
            assert page.evaluate("streams.filter(s=>s.url.includes('/api/chat/events') && s.readyState!==2).length") == 1
            page.evaluate("streams.find(s=>s.url.includes('/api/chat/events')).onmessage({data:JSON.stringify({type:'done',text:'Send final'})})")
            page.wait_for_timeout(100)
            page.evaluate("streams.find(s=>s.url.includes('/api/chat/events')).onmessage({data:JSON.stringify({type:'done',text:'STALE SEND'})})")
            assert 'STALE SEND' not in page.locator('body').inner_text()

        finally:
            browser.close()


def test_initial_live_turn_renders_final_without_js_errors():
    html = Template((Path(__file__).resolve().parents[1] / 'tower/templates/chat.html').read_text()).render(body_version='t', shell_version='')
    def route(r):
        path=r.request.url.split('http://body.test')[-1].split('?')[0]
        if _assets.serve(r, path):
            return
        if path=='/': return r.fulfill(content_type='text/html',body=html)
        payload={'alive':True,'turn_id':'initial'} if path=='/api/chat/active' else {'history':[]} if path=='/api/history' else {}
        return r.fulfill(content_type='application/json',body=json.dumps(payload))
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True,args=['--no-sandbox'])
        try:
            page=browser.new_page(); errors=[]; page.on('pageerror',lambda e:errors.append(str(e)))
            page.add_init_script('''window.streams=[];window.EventSource=class {constructor(url){this.url=url;this.readyState=1;streams.push(this);} close(){this.readyState=2;}};EventSource.OPEN=1;EventSource.CLOSED=2;''')
            page.route('**/*',route);page.goto('http://body.test/')
            page.wait_for_function("streams.some(s=>s.url.includes('/api/chat/events'))")
            page.evaluate("streams.find(s=>s.url.includes('/api/chat/events')).onmessage({data:JSON.stringify({type:'done',text:'Initial recovered final'})})")
            page.wait_for_timeout(250)
            assert errors==[]
            assert 'Initial recovered final' in page.locator('body').inner_text()
            page.evaluate("streams.find(s=>s.url.includes('/api/chat/events')).onmessage({data:JSON.stringify({type:'done',text:'STALE REPLY MUST NOT REPLACE'})})")
            assert 'STALE REPLY MUST NOT REPLACE' not in page.locator('body').inner_text()

        finally: browser.close()

def test_retry_rejects_previous_stream_events():
    html = Template((Path(__file__).resolve().parents[1] / 'tower/templates/chat.html').read_text()).render(body_version='t', shell_version='')
    active = {'alive': False}
    def route(r):
        path = r.request.url.split('http://body.test')[-1].split('?')[0]
        if _assets.serve(r, path):
            return
        if path == '/':
            return r.fulfill(content_type='text/html', body=html)
        if path == '/api/chat/send':
            active.update(alive=True, turn_id='sent-a')
            payload = {'turn_id': 'sent-a'}
        else:
            payload = active if path == '/api/chat/active' else {'history': []} if path == '/api/history' else {}
        return r.fulfill(content_type='application/json', body=json.dumps(payload))
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=['--no-sandbox'])
        try:
            page = browser.new_page()
            page.add_init_script('''window.streams=[]; window.EventSource=class {
              constructor(url){this.url=url;this.readyState=1;streams.push(this);}
              close(){this.readyState=2;}
            }; EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;''')
            page.route('**/*', route)
            page.goto('http://body.test/')
            page.wait_for_timeout(250)
            page.locator('#input').fill('hello')
            page.locator('#send').click()
            page.wait_for_function("streams.filter(s=>s.url.includes('/api/chat/events')).length===1")
            page.evaluate("window.dispatchEvent(new Event('online'))")
            page.wait_for_timeout(600)
            assert page.evaluate("streams.filter(s=>s.url.includes('/api/chat/events') && s.readyState!==2).length") == 1
            page.evaluate("streams.find(s=>s.url.includes('/api/chat/events')).onerror({})")
            page.wait_for_function("streams.filter(s=>s.url.includes('/api/chat/events')).length===2")
            page.evaluate("streams.filter(s=>s.url.includes('/api/chat/events'))[0].onerror({})")
            assert page.evaluate("streams.filter(s=>s.url.includes('/api/chat/events'))[1].readyState") != 2
            page.evaluate("streams.filter(s=>s.url.includes('/api/chat/events'))[0].onmessage({data:JSON.stringify({type:'done',text:'OLD RETRY SOURCE'})})")
            assert 'OLD RETRY SOURCE' not in page.locator('body').inner_text()
            page.evaluate("streams.filter(s=>s.url.includes('/api/chat/events'))[1].onmessage({data:JSON.stringify({type:'done',text:'Current retry final'})})")
            page.wait_for_function("document.body.innerText.includes('Current retry final')")
            assert 'Current retry final' in page.locator('body').inner_text()
        finally:
            browser.close()

def test_delayed_retry_does_not_replace_wake_repair():
    html = Template((Path(__file__).resolve().parents[1] / 'tower/templates/chat.html').read_text()).render(body_version='t', shell_version='')
    active = {'alive': False}
    def route(r):
        path = r.request.url.split('http://body.test')[-1].split('?')[0]
        if _assets.serve(r, path):
            return
        if path == '/':
            return r.fulfill(content_type='text/html', body=html)
        if path == '/api/chat/send':
            active.update(alive=True, turn_id='sent-a')
            payload = {'turn_id': 'sent-a'}
        else:
            payload = active if path == '/api/chat/active' else {'history': []} if path == '/api/history' else {}
        return r.fulfill(content_type='application/json', body=json.dumps(payload))
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=['--no-sandbox'])
        try:
            page = browser.new_page()
            page.add_init_script('''window.streams=[]; window.EventSource=class {
              constructor(url){this.url=url;this.readyState=1;streams.push(this);}
              close(){this.readyState=2;}
            }; EventSource.CONNECTING=0;EventSource.OPEN=1;EventSource.CLOSED=2;''')
            page.route('**/*', route)
            page.goto('http://body.test/')
            page.wait_for_timeout(250)
            page.locator('#input').fill('hello')
            page.locator('#send').click()
            page.wait_for_function("streams.filter(s=>s.url.includes('/api/chat/events')).length===1")
            page.evaluate("window.dispatchEvent(new Event('online'))")
            page.wait_for_timeout(400)
            assert page.evaluate("streams.filter(s=>s.url.includes('/api/chat/events') && s.readyState!==2).length") == 1
            page.evaluate("streams.find(s=>s.url.includes('/api/chat/events')).onerror({})")
            page.evaluate("window.dispatchEvent(new Event('online'))")
            page.wait_for_function("streams.filter(s=>s.url.includes('/api/chat/events')).length===2")
            page.wait_for_timeout(1400)
            assert page.evaluate("streams.filter(s=>s.url.includes('/api/chat/events')).length") == 2
        finally:
            browser.close()


def test_recall_uses_real_send_response_without_second_post():
    html=Template((Path(__file__).resolve().parents[1]/'tower/templates/chat.html').read_text()).render(body_version='t',shell_version='')
    posts=[]; errors=[]
    def route(r):
        path=r.request.url.split('http://body.test')[-1].split('?')[0]
        if _assets.serve(r, path):
            return
        if path=='/': return r.fulfill(content_type='text/html',body=html)
        if r.request.method=='POST': posts.append(path)
        payload={'turn_id':'recall-a'} if path=='/api/chat/send' else {'alive':False} if path=='/api/chat/active' else {'history':[]} if path=='/api/history' else {}
        return r.fulfill(content_type='application/json',body=json.dumps(payload))
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True,args=['--no-sandbox'])
        try:
            page=browser.new_page()
            page.on('pageerror',lambda e:errors.append(str(e)))
            page.add_init_script('''window.streams=[];window.EventSource=class {constructor(url){this.url=url;this.readyState=1;streams.push(this);} close(){this.readyState=2;}};EventSource.OPEN=1;EventSource.CLOSED=2;''')
            page.route('**/*',route);page.goto('http://body.test/');page.wait_for_selector('#compassDial')
            page.evaluate("const d=document.getElementById('compassDial'); d.add(new Option('Test','Test')); d.value='Test'; d.dispatchEvent(new Event('change'))")
            page.wait_for_function("() => streams.some(s=>s.url.includes('turn=recall-a'))")
            assert errors==[]
            assert '/api/chat/send' in posts
            assert '/api/chat' not in posts
            assert page.evaluate("streams.some(s=>s.url.includes('turn=recall-a'))")
        finally: browser.close()
