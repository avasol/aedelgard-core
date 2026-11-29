"""THE TRUE STRIP — acceptance test (written before the change).

Field wound (crossing rehearsal 2026-10-12): every reply on Discord carried
"🧭 — · 🧠 — · ◔ Ctx —". The router called present(str(reply)); str() threw
away the Reply's status (heading, model, context), so the strip had nothing.
Fix: present the Reply itself.
"""
import asyncio

from harness.channel_owners import InboundRouter, Owners
from harness.response_status import Reply


class Rec:
    def __init__(self, reply):
        self.reply = reply
        self.sent = []

    async def respond(self, content, channel_id):
        return self.reply

    async def send(self, conv, text, attachments=None):
        self.sent.append(text)


def test_channel_reply_carries_the_turns_status(tmp_path):
    status = {"heading": "aedelgard", "model": "claude-sonnet-5",
              "model_source": "response", "context_tokens": 1234,
              "context_window": 200000, "measurement": "measured"}
    rec = Rec(Reply("hello there", status))
    o = Owners(tmp_path)
    o.bind("tg", "42")
    r = InboundRouter("tg", o, respond=rec.respond, send=rec.send)
    asyncio.new_event_loop().run_until_complete(
        r.on_message({"conv": "c", "sender": "42", "text": "hi"}))
    out = rec.sent[-1]
    assert "hello there" in out
    assert "aedelgard" in out and "claude-sonnet-5" in out and "1,234" in out
