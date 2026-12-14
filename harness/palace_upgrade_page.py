"""The progress page for the palace upgrade (harness/palace_upgrade.py).

The upgrade runs at startup, before the harness or Tower opens the palace. The
launcher opens its window as soon as the Tower address answers, so while the
upgrade runs a small stdlib server answers on that same address instead:

    GET  /healthz            {"service": "aedelgard-body", "status": "upgrading"}
    GET  /upgrade/progress   the step list, bytes, counts, elapsed, time left
    POST /upgrade/cancel     restore the backup (same as a failure)
    POST /upgrade/retry      after a failure: try again
    POST /upgrade/continue   after a failure: start without the palace
    GET  anything else       the page

When the upgrade ends the server closes and Tower takes the port; the page
reloads into the chat by itself. Docker and headless runs get the same steps in
the log and never wait for a click.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import palace_upgrade as pu

log = logging.getLogger("aedelgard.palace.upgrade")

CHOICE_WAIT_S = 600   # how long a failed upgrade waits for Try again / Continue

PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Aedelgard: updating memory</title>
<style>body{font:15px/1.5 system-ui,sans-serif;background:#1b1712;color:#f3ead8;max-width:620px;margin:8vh auto;padding:0 20px}
h1{font-size:20px;font-weight:600}ol{padding-left:20px}li.done{opacity:.6}li.now{font-weight:600}
.bar{height:8px;background:#3a3127;border-radius:4px;overflow:hidden;margin:14px 0}.bar i{display:block;height:100%;background:#c8a05a;width:0}
.note{opacity:.75;font-size:13px}button{font:inherit;margin:12px 8px 0 0;padding:6px 14px;border-radius:6px;border:1px solid #5a4d3a;background:none;color:inherit;cursor:pointer}
pre{white-space:pre-wrap;font-size:12px;opacity:.8}</style></head><body>
<h1 id="h">Updating how your memories are stored</h1>
<p id="lead">Nothing is lost, and a full copy is saved first.</p>
<ol id="steps"></ol><div class="bar"><i id="bar"></i></div>
<p id="line" class="note"></p><p id="msg"></p><div id="btns"></div><pre id="det" hidden></pre>
<script>
function t(s){s=Math.round(s);return s<60?s+" s":Math.floor(s/60)+" min "+(s%60)+" s"}
function btn(label,path){var b=document.createElement("button");b.textContent=label;
 b.onclick=function(){fetch(path,{method:"POST"}).then(tick)};document.getElementById("btns").appendChild(b)}
function back(){fetch("/healthz").then(function(r){return r.json()}).then(function(j){
 if(j.status!=="upgrading")location.href="/chat";else setTimeout(back,1000)}).catch(function(){setTimeout(back,1000)})}
function tick(){fetch("/upgrade/progress").then(function(r){return r.json()}).then(function(s){
 var ol=document.getElementById("steps");ol.textContent="";
 s.steps.forEach(function(n,i){var li=document.createElement("li");li.textContent=n;
  li.className=i<s.step?"done":(i===s.step&&s.status==="running"?"now":"");ol.appendChild(li)});
 var pct=s.total_bytes?Math.min(100,100*s.done_bytes/s.total_bytes):0;
 document.getElementById("bar").style.width=(s.status==="done"?100:pct)+"%";
 var line="Elapsed "+t(s.elapsed)+". "+(s.eta==null?"Working out how long.":"About "+t(s.eta)+" left.");
 if(s.step>=4&&s.drawers)line+=" "+s.checked+" of "+s.drawers+" memories checked.";
 if(s.stalled_for>=60&&s.waiting_on)line+=" Still "+s.waiting_on+".";
 document.getElementById("line").textContent=s.status==="running"?line:"";
 document.getElementById("msg").textContent=s.message||"";
 var b=document.getElementById("btns");b.textContent="";
 if(s.status==="running"&&s.step<5)btn("Cancel","/upgrade/cancel");
 if(s.status==="failed"||s.status==="cancelled"){document.getElementById("h").textContent="The memory update stopped";
  btn("Try again","/upgrade/retry");btn("Continue without the palace","/upgrade/continue");
  var d=document.getElementById("det");d.textContent=s.error||"";
  var sd=document.createElement("button");sd.textContent="Show details";sd.onclick=function(){d.hidden=!d.hidden};b.appendChild(sd)}
 if(s.status==="done"){document.getElementById("h").textContent="Memory updated";setTimeout(back,1500);return}
 if(s.status==="continue"){back();return}
 setTimeout(tick,700)}).catch(function(){setTimeout(back,1000)})}
tick();
</script></body></html>"""


class _Session:
    def __init__(self, palace_dir: Path):
        self.palace_dir = palace_dir
        self.progress = pu.Progress()
        self.choice = threading.Event()
        self.retry = False

    def run(self) -> dict:
        while True:
            self.progress = pu.Progress()
            self.retry = False
            self.choice.clear()
            final = pu.run(self.palace_dir, self.progress)
            if final["status"] == "done" or _headless():
                return final
            self.choice.wait(CHOICE_WAIT_S)
            if not self.retry:
                return final


def _headless() -> bool:
    return any(os.environ.get(k, "").strip().lower() in ("1", "true", "yes")
               for k in ("AEDELGARD_HEADLESS", "AEDELGARD_NO_TRAY")) or os.environ.get("AEDELGARD_BODY") != "1"


def _handler(session: _Session):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype):
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path.startswith("/healthz"):
                return self._send(200, json.dumps({"service": "aedelgard-body", "status": "upgrading"}),
                                  "application/json")
            if self.path.startswith("/upgrade/progress"):
                return self._send(200, json.dumps(session.progress.snapshot()), "application/json")
            return self._send(200, PAGE, "text/html; charset=utf-8")

        def do_POST(self):
            if self.path == "/upgrade/cancel":
                session.progress.cancel.set()
            elif self.path == "/upgrade/retry":
                session.retry = True
                session.choice.set()
            elif self.path == "/upgrade/continue":
                session.progress.update(status="continue")
                session.choice.set()
            else:
                return self._send(404, "{}", "application/json")
            return self._send(200, "{}", "application/json")
    return H


def run_if_needed(palace_dir=None, host: str | None = None, port: int | None = None) -> dict | None:
    """Upgrade the palace at startup if it needs it, with the page up meanwhile.
    Returns the final state, or None when there was nothing to do. Never raises."""
    try:
        if os.environ.get("AEDELGARD_NO_PALACE") == "1":
            return None
        palace_dir = Path(palace_dir or os.environ.get("MEMPALACE_PATH") or "")
        if not str(palace_dir) or not pu.needs_upgrade(palace_dir):
            return None
    except Exception as e:
        log.warning("palace upgrade check skipped: %s", e)
        return None
    session = _Session(palace_dir)
    server = None
    try:
        if port is None:
            try:
                port = int(os.environ.get("TOWER_PORT", "8080"))
            except ValueError:
                port = 8080
        server = ThreadingHTTPServer((host or os.environ.get("TOWER_HOST", "127.0.0.1"), port),
                                     _handler(session))
        threading.Thread(target=server.serve_forever, name="upgrade-page", daemon=True).start()
    except OSError as e:
        log.warning("upgrade page not served (%s); the upgrade still runs", e)
        server = None
    try:
        final = session.run()
        if final["status"] == "done" and server:
            time.sleep(2.0)   # let the page show "Memory updated"
        return final
    finally:
        if server:
            server.shutdown()
            server.server_close()
