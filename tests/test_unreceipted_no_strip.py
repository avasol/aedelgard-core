"""THE CLEAR WINDOW — bug 2: no empty status strip on unreceipted text.

Field evidence (kin forensics on a 1.28.19-mind Windows body, 2026-10-24):
103 of 247 assistant history entries rendered "🧭 — · 🧠 — · ◔ Ctx —" —
boot banners and cross-posted routine cards, i.e. text that never passed
through a turn and so has NO receipt. A strip of pure dashes says nothing
and looks broken. Contract: present() decorates only text whose status is
KNOWN (a Reply, or a stored receipt). Unreceipted text is returned bare.
A receipted reply whose usage was merely unavailable keeps its strip
(it still knows heading + model) — see test_response_status.
"""
import asyncio
from types import SimpleNamespace as NS

import pytest

from harness import response_status as rs


@pytest.fixture(autouse=True)
def isolated_heading(monkeypatch):
    monkeypatch.setattr(rs, 'heading', lambda a: getattr(a, 'heading', 'Synthetic'))
    monkeypatch.delenv('AGENT_CONTEXT_WINDOW', raising=False)


class Agent:
    def __init__(self, root):
        self.memory = NS(memory_dir=root / 'memory')
        self.provider = NS(name='anthropic')
        self.model = 'configured-model'
        self.history = []

    @rs.with_status
    async def respond(self, text, raw=None):
        if raw is not None:
            self.last_raw_response = raw
        return text


def _raw(model='actual-model'):
    return NS(model=model, usage=NS(input_tokens=100, output_tokens=5,
              cache_read_input_tokens=30, cache_creation_input_tokens=10))


def test_unreceipted_text_without_agent_is_bare():
    assert rs.present('Body started. Mind 1.28.19.') == 'Body started. Mind 1.28.19.'


def test_unreceipted_text_with_agent_is_bare(tmp_path):
    a = Agent(tmp_path)
    assert rs.present('🌅 Morning — routine card', a) == '🌅 Morning — routine card'


def test_no_dash_strip_ever_for_unknown_status(tmp_path):
    out = rs.present('anything at all', Agent(tmp_path))
    assert '🧭' not in out and 'Ctx' not in out and '🧠' not in out


def test_receipted_reply_keeps_its_strip(tmp_path):
    a = Agent(tmp_path)
    r = asyncio.run(a.respond('a real turn', _raw()))
    out = rs.present(r)
    assert out.startswith('🧭 **Synthetic**')
    assert 'a real turn' in out


def test_stored_receipt_still_presents_strip_after_restart(tmp_path):
    a = Agent(tmp_path)
    r = asyncio.run(a.respond('unique receipted answer', _raw()))
    b = Agent(tmp_path)
    assert rs.present('unique receipted answer', b) == rs.present(r)
    assert rs.present('unique receipted answer', b).startswith('🧭')


def test_blank_stays_blank():
    assert rs.present('') == ''
    assert rs.present(None) == ''


def test_status_of_contract_unchanged_for_unknown(tmp_path):
    # The JSON status field the UI may read stays the honest 'unavailable'
    # record; only the presented TEXT drops the empty strip.
    s = rs.status_of('old answer', Agent(tmp_path))
    assert s['model'] is None and s['measurement'] == 'unavailable'
