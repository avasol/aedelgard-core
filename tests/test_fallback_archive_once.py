"""I-017 — the fallback prepare step must archive ONCE, and only after a call lands.

THE WOUND (measured on the live body, mind 1.28.55): `_prepare_fallback_history`
runs per rung attempt of EVERY API call, and it wrote to durable memory every
time — `self._archive_trim_slice(history[:cut], channel_id)` — while returning a
suffix and never touching the live list. So a conversation at its ceiling
re-queued the SAME prefix on every call: 44 archive jobs in one afternoon, 44
byte-identical directories (297465 B / 4837 lines each, differing only at the
`archived:` timestamp), and 13,328 excess duplicate drawers in the palace.

THE CUT (option (a), pure prepare): the prepare step STAGES the slice; the
archive is committed once, on a successful call, and only for a prefix that has
not already been archived for this channel.

RED-FIRST, against the unpatched tree:
  * test_prepare_is_pure_it_stages_and_does_not_archive FAILED — the prepare
    step wrote to durable memory.
  * test_n_calls_with_the_same_history_archive_exactly_once FAILED with 3
    archives queued for 3 calls over the same history.
  * test_a_failed_call_archives_nothing FAILED — nothing stages, yet the write
    happened during prepare regardless of the call's fate.
Green after the cut. The per-call contract kept by tests/test_fallback_capacity.py
is EXTENDED there, never weakened.
"""
import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from harness.agent import GaladrielAgent
from harness.providers import FallbackProvider, _Rung


LONG = {"role": "user", "content": "x" * 90000}
TAIL = [{"role": "assistant", "content": "old"},
        {"role": "user", "content": "current"}]


def bare(capacity):
    a = object.__new__(GaladrielAgent)
    a.capacity_resolver = lambda m, p: capacity
    a.context_window = 100000
    a.history_token_budget = 70000
    a._archive_trim_slice = Mock()
    # bare() bypasses __init__; carry the per-channel state the real object has.
    a._fallback_archive_stage = {}
    a._fallback_archived = {}
    return a


def prepare(a, history, channel="c"):
    return a._prepare_fallback_history(
        SimpleNamespace(name="local"), "tiny", history,
        system=[], tools=[], max_tokens=1000, channel_id=channel)


def test_prepare_is_pure_it_stages_and_does_not_archive():
    """The prepare step must not write durable memory — it runs per rung, per call."""
    a = bare(20000)
    history = [LONG] + TAIL
    prepare(a, history)
    a._archive_trim_slice.assert_not_called()


def test_n_calls_with_the_same_history_archive_exactly_once():
    """THE ACCEPTANCE TEST: N calls over one history -> exactly ONE archive."""
    a = bare(20000)
    history = [LONG] + TAIL
    for _ in range(3):
        prepare(a, history)
    a._flush_fallback_archive("c")
    assert a._archive_trim_slice.call_count == 1
    assert a._archive_trim_slice.call_args.args[0] == history[:2]
    assert a._archive_trim_slice.call_args.args[1] == "c"
    assert len(history) == 3, "the live history must never be mutated by prepare"


def test_a_second_turn_over_the_same_prefix_does_not_archive_again():
    """Dedupe is per (channel, prefix identity), not merely per call."""
    a = bare(20000)
    history = [LONG] + TAIL
    prepare(a, history)
    a._flush_fallback_archive("c")
    prepare(a, history)
    a._flush_fallback_archive("c")
    assert a._archive_trim_slice.call_count == 1


def test_a_genuinely_new_prefix_is_still_archived():
    """Dedupe must not become amnesia: a different head is a different slice."""
    a = bare(20000)
    first = [LONG] + TAIL
    prepare(a, first)
    a._flush_fallback_archive("c")
    second = [{"role": "user", "content": "y" * 90000}] + TAIL
    prepare(a, second)
    a._flush_fallback_archive("c")
    assert a._archive_trim_slice.call_count == 2


def test_channels_do_not_share_a_dedupe_record():
    a = bare(20000)
    history = [LONG] + TAIL
    prepare(a, list(history), channel="one")
    a._flush_fallback_archive("one")
    prepare(a, list(history), channel="two")
    a._flush_fallback_archive("two")
    assert a._archive_trim_slice.call_count == 2


def test_a_failed_call_archives_nothing():
    """Fail-closed: no durable write without a successful call."""
    a = bare(20000)
    history = [LONG] + TAIL

    class Down:
        name = "local"

        async def complete(self, **kw):
            raise ConnectionError("down")

    f = FallbackProvider([_Rung("primary", Down, "big")])
    def do_prepare(p, m, h):
        return prepare(a, h)
    with pytest.raises(ConnectionError):
        asyncio.run(f.complete(model="big", max_tokens=1000, system=[], tools=[],
                               messages=history, prepare_request=do_prepare,
                               on_success=lambda p, m: a._on_fallback_success(p, m, "c")))
    a._archive_trim_slice.assert_not_called()
    assert a._fallback_archive_stage.get("c") is not None, "the slice is STAGED, not written"


def test_a_successful_fallback_chain_archives_once_per_call():
    """Through the real FallbackProvider: the hook fires only when a rung lands."""
    a = bare(20000)
    history = [LONG] + TAIL

    class Down:
        name = "local"

        async def complete(self, **kw):
            raise ConnectionError("down")

    class Up:
        name = "local"

        async def complete(self, **kw):
            return "ok"

    f = FallbackProvider([_Rung("primary", Down, "big"),
                          _Rung("secondary", Up, "small")])

    def do_prepare(p, m, h):
        return prepare(a, h)

    async def run():
        for _ in range(3):
            await f.complete(model="big", max_tokens=1000, system=[], tools=[],
                             messages=history, prepare_request=do_prepare,
                             on_success=lambda p, m: a._on_fallback_success(p, m, "c"))

    asyncio.run(run())
    assert a._archive_trim_slice.call_count == 1
    assert len(history) == 3


def test_the_dedupe_record_is_bounded():
    """A long-lived channel must not accumulate prefix identities forever."""
    a = bare(20000)
    for i in range(300):
        a._fallback_archived.setdefault("c", set()).add(f"id-{i}")
    seen = a._fallback_archived["c"]
    assert len(seen) >= 256
    # The cap is enforced by the flush path, not by external trimming.
    stage = [{"role": "user", "content": "z" * 90000}] + TAIL
    a._stage_fallback_archive(stage, "c")
    a._flush_fallback_archive("c")
    assert len(a._fallback_archived["c"]) <= 256


def test_no_staging_when_nothing_is_dropped():
    """A history that fits the destination must not stage or archive anything."""
    a = bare(1000000)
    history = [{"role": "user", "content": "small"}]
    result = prepare(a, history)
    assert result == history
    a._flush_fallback_archive("c")
    a._archive_trim_slice.assert_not_called()
