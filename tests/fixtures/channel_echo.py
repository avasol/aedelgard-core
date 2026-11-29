"""A fixture channel for tests/test_channel_host.py (SPEC_channels §4).

Records what the body sends into $HOME/seen.jsonl and lets the test inject
inbound traffic through a `test_inject` notification.
"""
import json
import os
import time
from pathlib import Path

from harness.channel_server import ChannelServer

srv = ChannelServer()
SEEN = Path(os.environ["HOME"]) / "seen.jsonl"


def _record(method, params):
    with open(SEEN, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"method": method, "params": params}) + "\n")


@srv.on("hello")
def hello(params):
    _record("hello", dict(params, pid=os.getpid(), t=time.time()))
    srv.notify("status", {"connected": True, "account": "fixture-bot"})
    return {"account": "fixture-bot"}


@srv.on("deliver")
def deliver(params):
    _record("deliver", params)
    return {"ok": True}


@srv.on("ask_approval")
def ask(params):
    _record("ask_approval", params)
    cmd = params.get("command", "")
    if "auto-yes" in cmd:
        srv.notify("approval_answer", {"id": params["id"], "sender": "42", "approved": True})
    if "auto-stranger" in cmd:
        srv.notify("approval_answer", {"id": params["id"], "sender": "99", "approved": True})


@srv.on("ask_choice")
def ask_choice(params):
    _record("ask_choice", params)


@srv.on("approval_closed")
def closed(params):
    _record("approval_closed", params)


@srv.on("test_inject")
def inject(params):
    srv.notify(params["method"], params["params"])


@srv.on("test_env")
def env(params):
    return {"keys": sorted(os.environ.keys()), "key": srv.key("fixture")}


@srv.on("shutdown")
def bye(params):
    _record("bye", {"pid": os.getpid(), "t": time.time()})


@srv.on("test_crash")
def crash(params):
    os._exit(3)


srv.run()
