"""Regression tests for harness/tls_trust.py — THE ANCHORED TRUST ROOT.

Field wound (2026-09-30, the iMac): a frozen macOS body died at
`[SSL: CERTIFICATE_VERIFY_FAILED] unable to get local issuer certificate`
fetching its Mind manifest, because a PyInstaller bundle bakes the BUILDER's
OpenSSL cert paths — absent on the user's Mac — and shipped certifi's cacert.pem
as data only. The Mind could never arrive, so the body sat at /setup forever.

These tests assert the mechanism, not the environment: given a bundle layout
whose ambient store is empty, anchor_tls points SSL_CERT_FILE at a CA file that
EXISTS; and given no candidate at all it returns None without raising.

Run: python -m pytest tests/test_tls_trust.py -q
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from harness import tls_trust


def test_default_store_is_usable_returns_bool():
    """The probe must never raise — an unusable store is the whole point."""
    assert isinstance(tls_trust.default_store_is_usable(), bool)


def test_candidate_bundles_finds_certifi_cacert():
    """On any machine with certifi importable, its cacert.pem is a candidate."""
    cands = list(tls_trust._candidate_bundles())
    assert cands, "expected at least one CA bundle candidate"
    assert all(p.is_file() for p in cands), "every candidate must be a real file"


def test_anchor_sets_ssl_cert_file_when_forced(monkeypatch):
    """Forced anchor must point the stdlib at a file that exists."""
    for var in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE"):
        monkeypatch.delenv(var, raising=False)
    used = tls_trust.anchor_tls(force=True)
    assert used and Path(used).is_file(), "forced anchor must resolve a real file"
    assert os.environ["SSL_CERT_FILE"] == used
    assert os.environ["REQUESTS_CA_BUNDLE"] == used


def test_anchor_respects_an_existing_valid_env(monkeypatch, tmp_path):
    """A caller who already set a valid bundle must not be overridden."""
    fake = tmp_path / "ca.pem"
    fake.write_text("-----BEGIN CERTIFICATE-----\n")
    monkeypatch.setenv("SSL_CERT_FILE", str(fake))
    used = tls_trust.anchor_tls(force=True)
    assert used == str(fake)


def test_no_candidate_returns_none_without_raising(monkeypatch):
    """A body with no CA anywhere must still boot — anchor just gives up."""
    monkeypatch.setattr(tls_trust, "_candidate_bundles", lambda: iter(()))
    for var in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE"):
        monkeypatch.delenv(var, raising=False)
    assert tls_trust.anchor_tls(force=True) is None


def test_entry_points_call_the_anchor():
    """The anchor must be wired at every process entry, or the wound recurs."""
    root = Path(__file__).resolve().parent.parent
    for rel in ("packaging/common/shell.py", "main.py",
                "packaging/common/body_launch.py"):
        text = (root / rel).read_text(encoding="utf-8")
        assert "anchor_tls" in text, f"{rel} does not anchor TLS"
