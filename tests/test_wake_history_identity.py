"""A discovered reply must not be painted twice by history reconciliation."""
import json
from pathlib import Path
from jinja2 import Template
from playwright.sync_api import sync_playwright
import _assets


def test_discovered_final_is_not_duplicated_by_real_history():
    html=Template((Path(__file__).resolve().parents[1]/'tower/templates/chat.html').read_text()).render(body_version='t',shell_version='')
    active={'alive':False}
    history=[{'role':'user','text':'hello'}]
    def route(r):
        path=r.request.url.split('http://body.test')[-1].split('?')[0]
        if _assets.serve(r, path): return
        if path=='/': return r.fulfill(content_type='text/html',body=html)
        payload=active if path=='/api/chat/active' else {'history':history} if path=='/api/history' else {}
        return r.fulfill(content_type='application/json',body=json.dumps(payload))
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True,args=['--no-sandbox'])
        try:
            page=browser.new_page()
            page.add_init_script('''window.streams=[];window.EventSource=class {constructor(url){this.url=url;this.readyState=1;streams.push(this);} close(){this.readyState=2;}};EventSource.OPEN=1;EventSource.CLOSED=2;''')
            page.route('**/*',route);page.goto('http://body.test/');page.wait_for_timeout(300)
            active.update(alive=True,turn_id='wake-a')
            page.evaluate("window.dispatchEvent(new Event('online'))")
            page.wait_for_function("streams.some(s=>s.url.includes('/api/chat/events'))")
            history.extend([{'role':'assistant','text':'Unique wake reply','turn':'wake-a'}, {'role':'assistant','text':'Independent notice','turn':'other'}])
            active.update(alive=False)
            page.evaluate("streams.find(s=>s.url.includes('/api/chat/events')).onmessage({data:JSON.stringify({type:'done',text:'Unique wake reply'})})")
            page.wait_for_timeout(500)
            assert page.locator('body').inner_text().count('Unique wake reply')==1
            assert page.locator('body').inner_text().count('Independent notice')==1
        finally:
            browser.close()


def test_old_discovered_finalizer_cannot_clear_new_wake_turn():
    html=Template((Path(__file__).resolve().parents[1]/'tower/templates/chat.html').read_text()).render(body_version='t',shell_version='')
    active={'alive':False}; held=[]; delay={'on':False}
    def route(r):
        path=r.request.url.split('http://body.test')[-1].split('?')[0]
        if _assets.serve(r, path): return
        if path=='/': return r.fulfill(content_type='text/html',body=html)
        if path=='/api/history' and delay['on']:
            held.append(r); return
        payload=active if path=='/api/chat/active' else {'history':[]} if path=='/api/history' else {}
        return r.fulfill(content_type='application/json',body=json.dumps(payload))
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True,args=['--no-sandbox'])
        try:
            page=browser.new_page()
            page.add_init_script('''window.streams=[];window.EventSource=class {constructor(url){this.url=url;this.readyState=1;streams.push(this);} close(){this.readyState=2;}};EventSource.OPEN=1;EventSource.CLOSED=2;''')
            page.route('**/*',route);page.goto('http://body.test/');page.wait_for_timeout(300)
            active.update(alive=True,turn_id='old-turn')
            page.evaluate("window.dispatchEvent(new Event('online'))")
            page.wait_for_function("streams.some(s=>s.url.includes('old-turn'))")
            delay['on']=True
            page.evaluate("streams.find(s=>s.url.includes('old-turn')).onmessage({data:JSON.stringify({type:'done',text:'Old final'})})")
            page.wait_for_timeout(150)
            assert held
            active.update(alive=True,turn_id='new-turn')
            page.evaluate("window.dispatchEvent(new Event('online'))")
            page.wait_for_function("streams.some(s=>s.url.includes('new-turn'))")
            assert page.locator('#send').evaluate("e=>e.classList.contains('halt')")
            delay['on']=False
            for r in held:
                r.fulfill(content_type='application/json',body=json.dumps({'history':[{'role':'assistant','text':'Old final','turn':'old-turn'}]}))
            page.wait_for_timeout(250)
            assert page.locator('#send').evaluate("e=>e.classList.contains('halt')"), 'old finalizer cleared new live turn'
        finally:
            browser.close()


def test_wake_repair_reuses_send_reply_bubble():
    html=Template((Path(__file__).resolve().parents[1]/'tower/templates/chat.html').read_text()).render(body_version='t',shell_version='')
    active={'alive':False}
    def route(r):
        path=r.request.url.split('http://body.test')[-1].split('?')[0]
        if _assets.serve(r, path): return
        if path=='/': return r.fulfill(content_type='text/html',body=html)
        if path=='/api/chat/send':
            active.update(alive=True,turn_id='sent-a'); payload={'turn_id':'sent-a'}
        else:
            payload=active if path=='/api/chat/active' else {'history':[]} if path=='/api/history' else {}
        return r.fulfill(content_type='application/json',body=json.dumps(payload))
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True,args=['--no-sandbox'])
        try:
            page=browser.new_page()
            page.add_init_script('''window.streams=[];window.EventSource=class {constructor(url){this.url=url;this.readyState=1;streams.push(this);} close(){this.readyState=2;}};EventSource.OPEN=1;EventSource.CLOSED=2;''')
            page.route('**/*',route);page.goto('http://body.test/');page.wait_for_timeout(300)
            page.locator('#input').fill('hello');page.locator('#send').click()
            page.wait_for_function("streams.some(s=>s.url.includes('/api/chat/events'))")
            assert page.locator('.msg.assistant').count()==1
            page.evaluate("streams.find(s=>s.url.includes('/api/chat/events')).onerror({});window.dispatchEvent(new Event('online'))")
            page.wait_for_function("streams.filter(s=>s.url.includes('/api/chat/events')).length===2")
            assert page.locator('.msg.assistant').count()==1, 'repair created a second reply bubble'
            page.evaluate("streams.filter(s=>s.url.includes('/api/chat/events')).at(-1).onmessage({data:JSON.stringify({type:'done',text:'Repaired reply'})})")
            page.wait_for_timeout(200)
            assert page.locator('.msg.assistant').count()==1
            assert page.locator('.msg.assistant').inner_text().count('Repaired reply')==1
        finally:
            browser.close()


def test_recall_final_is_not_duplicated_by_history_poll():
    html=Template((Path(__file__).resolve().parents[1]/'tower/templates/chat.html').read_text()).render(body_version='t',shell_version='')
    history=[]
    def route(r):
        path=r.request.url.split('http://body.test')[-1].split('?')[0]
        if _assets.serve(r, path): return
        if path=='/': return r.fulfill(content_type='text/html',body=html)
        payload={'turn_id':'recall-a'} if path=='/api/chat/send' else {'alive':False} if path=='/api/chat/active' else {'history':history} if path=='/api/history' else {}
        return r.fulfill(content_type='application/json',body=json.dumps(payload))
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True,args=['--no-sandbox'])
        try:
            page=browser.new_page()
            page.add_init_script('''window.streams=[];window.EventSource=class {constructor(url){this.url=url;this.readyState=1;streams.push(this);} close(){this.readyState=2;}};EventSource.OPEN=1;EventSource.CLOSED=2;''')
            page.route('**/*',route);page.goto('http://body.test/');page.wait_for_timeout(300)
            page.evaluate("const d=document.getElementById('compassDial'); d.add(new Option('Test','Test')); d.value='Test'; d.dispatchEvent(new Event('change'))")
            page.wait_for_function("streams.some(s=>s.url.includes('turn=recall-a'))")
            history.extend([{'role':'assistant','text':'Unique recall answer','turn':'recall-a'}, {'role':'assistant','text':'Unrelated update','turn':'other'}])
            page.evaluate("streams.find(s=>s.url.includes('turn=recall-a')).onmessage({data:JSON.stringify({type:'done',text:'Unique recall answer'})})")
            page.wait_for_timeout(5500)
            assert page.locator('body').inner_text().count('Unique recall answer')==1
            assert page.locator('body').inner_text().count('Unrelated update')==1
        finally:
            browser.close()


def test_old_live_stream_error_cannot_clear_new_wake_owner():
    html=Template((Path(__file__).resolve().parents[1]/'tower/templates/chat.html').read_text()).render(body_version='t',shell_version='')
    active={'alive':False}
    def route(r):
        path=r.request.url.split('http://body.test')[-1].split('?')[0]
        if _assets.serve(r, path): return
        if path=='/': return r.fulfill(content_type='text/html',body=html)
        payload=active if path=='/api/chat/active' else {'history':[]} if path=='/api/history' else {}
        return r.fulfill(content_type='application/json',body=json.dumps(payload))
    with sync_playwright() as p:
        browser=p.chromium.launch(headless=True,args=['--no-sandbox'])
        try:
            page=browser.new_page()
            page.add_init_script('''window.streams=[];window.EventSource=class {constructor(url){this.url=url;this.readyState=1;streams.push(this);} close(){this.readyState=2;}};EventSource.OPEN=1;EventSource.CLOSED=2;''')
            page.route('**/*',route);page.goto('http://body.test/');page.wait_for_timeout(300)
            active.update(alive=True,turn_id='old')
            page.evaluate("window.dispatchEvent(new Event('online'))")
            page.wait_for_function("streams.some(s=>s.url.includes('turn=old'))")
            active.update(alive=True,turn_id='new')
            page.evaluate("window.dispatchEvent(new Event('online'))")
            page.wait_for_function("streams.some(s=>s.url.includes('turn=new'))")
            page.evaluate("streams.find(s=>s.url.includes('turn=old')).onerror({})")
            assert page.locator('#send').evaluate("e=>e.classList.contains('halt')"), 'old stream error cleared new owner'
            assert page.evaluate("streams.filter(s=>s.url.includes('/api/chat/events')&&s.readyState!==2).length")==1
        finally:
            browser.close()
