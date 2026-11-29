"""Nine Invariants Wave 3 — channel_owners non-ASCII compare_digest tests (D3).

Covers:
  D3: Accented / non-ASCII stranger input to try_pair must never raise TypeError
      from hmac.compare_digest; it must return False, increment failed attempts,
      and burn the pairing code after MAX_PAIR_ATTEMPTS.
"""
from __future__ import annotations


def test_d3_try_pair_non_ascii_counts_as_failed_attempt_without_raising(tmp_path):
    """Non-ASCII input (e.g. accented letters or emoji) must return False and
    increment the attempt counter rather than raising TypeError."""
    from harness.channel_owners import Owners, MAX_PAIR_ATTEMPTS

    owners = Owners(tmp_path)
    code = owners.start_pair("discord", now=1000.0)
    assert code

    # Each non-ASCII attempt must return False cleanly (never raise TypeError)
    for idx in range(MAX_PAIR_ATTEMPTS):
        ok = owners.try_pair("discord", "stranger-1", f"café-åäö-{idx}", now=1001.0 + idx)
        assert ok is False

    # After MAX_PAIR_ATTEMPTS failed tries, even the real code must be burned
    assert owners.try_pair("discord", "owner-1", code, now=1010.0) is False
