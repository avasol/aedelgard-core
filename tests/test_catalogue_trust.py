"""CATALOGUE TRUST CHAIN (SPEC_extensions.md §9.5, 2026-10-07). Planner-written, protected.

Bodies ship the catalogue ROOT public key(s) in CATALOGUE_ROOTS. The root never
stamps packages: it signs a short DELEGATION certificate for a working key
(cat-N). A review signature carries its delegation, so a body can verify
root -> cat-N -> package offline, and a new working key needs no body release.
The same chain signs catalogue documents (the index, the recall list); the
recall list may also be signed by a root directly (the emergency path).
A revoked working key never counts as reviewed.
"""
import json

import pytest

from harness import ext_signing as s

ROOT1_PUB = "ed25519:TczTmkbz8llPu5twjicPv5eJTMy_2H00pR3LAvT5hj4"
# The real, public delegation minted 2026-10-07 (no private material).
REAL_CAT1 = {
    "issued": "2026-10-07T12:31:50Z", "issuer": "root-1", "key_id": "cat-1",
    "public": "ed25519:J0_nmb9Bti3cpbwdB6ftmuWARgrb6A0cDWTHcTnJ6zg",
    "purpose": "catalogue-review",
    "sig": "yzBS_Cf6wi9RDp7hxPgUHPoko1JlZ3M9MGPy-A-0qaNm0qAjbzMvdt_GcDuXadrbjK79b7eFxLMbSw1N5AItCA",
    "v": 1,
}


def _meta(**over):
    m = {"format": 1, "name": "rhythms", "version": "1.0.0", "kind": "declarative",
         "sha256": "ab" * 32, "files": ["extension.json"], "exported": "2026-10-07"}
    m.update(over)
    return m


@pytest.fixture
def chain():
    root = s.generate_key()
    cat = s.generate_key()
    roots = {"root-t": root["public"]}
    cert = s.make_delegation(root, "root-t", "cat-t", cat["public"], issued="2026-10-07T00:00:00Z")
    return {"root": root, "cat": cat, "roots": roots, "cert": cert}


def _signed(meta, author, chain, cert=None, key_id="cat-t"):
    meta = dict(meta)
    a = s.sign_author(meta, author)
    r = s.sign_review(meta, author["public"], chain["cat"], key_id,
                      delegation=cert if cert is not None else chain["cert"])
    meta["signatures"] = [a, r]
    return meta


# ── the shipped root ──────────────────────────────────────────────────

def test_root_shipped_and_direct_keys_still_empty():
    assert s.CATALOGUE_ROOTS == {"root-1": ROOT1_PUB}
    assert s.CATALOGUE_KEYS == {}
    assert s.REVOKED_KEY_IDS == set()


def test_real_cat1_delegation_verifies_against_shipped_root():
    assert s.verify_delegation(REAL_CAT1) == REAL_CAT1["public"]


def test_domain_constant_matches_minted_certificates():
    assert s.DOMAIN_DELEGATION == b"aedelgard-catalogue-delegation-v1\n"


# ── delegations ───────────────────────────────────────────────────────

def test_make_delegation_shape(chain):
    c = chain["cert"]
    assert set(c) == {"v", "key_id", "public", "issued", "purpose", "issuer", "sig"}
    assert c["v"] == 1 and c["purpose"] == "catalogue-review" and c["issuer"] == "root-t"
    assert s.verify_delegation(c, roots=chain["roots"]) == chain["cat"]["public"]


@pytest.mark.parametrize("field,value", [
    ("public", "ed25519:" + "A" * 43), ("key_id", "cat-x"), ("purpose", "other"),
    ("v", 2), ("issued", "2030-01-01T00:00:00Z")])
def test_tampered_delegation_refused(chain, field, value):
    c = dict(chain["cert"])
    c[field] = value
    with pytest.raises(s.SigningError):
        s.verify_delegation(c, roots=chain["roots"])


def test_unknown_issuer_refused(chain):
    with pytest.raises(s.SigningError):
        s.verify_delegation(chain["cert"], roots={"root-other": chain["root"]["public"]})


def test_delegation_signed_by_wrong_root_refused(chain):
    other = s.generate_key()
    with pytest.raises(s.SigningError):
        s.verify_delegation(chain["cert"], roots={"root-t": other["public"]})


@pytest.mark.parametrize("bad", [None, [], "x", {"v": 1}])
def test_malformed_delegation_refused(chain, bad):
    with pytest.raises(s.SigningError):
        s.verify_delegation(bad, roots=chain["roots"])


# ── reviews through the chain ─────────────────────────────────────────

def test_review_via_delegation_counts(chain):
    author = s.generate_key()
    meta = _signed(_meta(), author, chain)
    res = s.verify(meta, catalogue_keys={}, catalogue_roots=chain["roots"])
    assert res["reviewed"] is True and res["review_key_id"] == "cat-t"


def test_review_with_mismatched_key_id_refused(chain):
    author = s.generate_key()
    meta = _signed(_meta(), author, chain, key_id="cat-other")
    with pytest.raises(s.SigningError):
        s.verify(meta, catalogue_keys={}, catalogue_roots=chain["roots"])


def test_review_by_other_key_than_delegated_refused(chain):
    author = s.generate_key()
    impostor = s.generate_key()
    meta = dict(_meta())
    a = s.sign_author(meta, author)
    r = s.sign_review(meta, author["public"], impostor, "cat-t", delegation=chain["cert"])
    meta["signatures"] = [a, r]
    with pytest.raises(s.SigningError):
        s.verify(meta, catalogue_keys={}, catalogue_roots=chain["roots"])


def test_tampered_delegation_inside_review_refused(chain):
    author = s.generate_key()
    cert = dict(chain["cert"], public=s.generate_key()["public"])
    meta = _signed(_meta(), author, chain, cert=cert)
    with pytest.raises(s.SigningError):
        s.verify(meta, catalogue_keys={}, catalogue_roots=chain["roots"])


def test_delegation_from_unknown_root_is_a_note_not_tampering(chain):
    author = s.generate_key()
    meta = _signed(_meta(), author, chain)
    res = s.verify(meta, catalogue_keys={}, catalogue_roots={"root-1": ROOT1_PUB})
    assert res["reviewed"] is False
    assert any("root-t" in n for n in res["notes"])


def test_revoked_key_is_not_reviewed(chain):
    author = s.generate_key()
    meta = _signed(_meta(), author, chain)
    res = s.verify(meta, catalogue_keys={}, catalogue_roots=chain["roots"],
                   revoked={"cat-t"})
    assert res["reviewed"] is False
    assert any("revoked" in n for n in res["notes"])


def test_sign_review_without_delegation_unchanged(chain):
    author = s.generate_key()
    r = s.sign_review(_meta(), author["public"], chain["cat"], "cat-t")
    assert set(r) == {"by", "key_id", "sig"}
    r2 = s.sign_review(_meta(), author["public"], chain["cat"], "cat-t", delegation=chain["cert"])
    assert r2["delegation"] == chain["cert"] and r2["sig"] == r["sig"]


def test_direct_catalogue_key_still_works(chain):
    author = s.generate_key()
    meta = dict(_meta())
    a = s.sign_author(meta, author)
    r = s.sign_review(meta, author["public"], chain["cat"], "cat-d")
    meta["signatures"] = [a, r]
    res = s.verify(meta, catalogue_keys={"cat-d": chain["cat"]["public"]}, catalogue_roots={})
    assert res["reviewed"] is True


# ── signed catalogue documents ───────────────────────────────────────

def test_document_round_trip_with_working_key(chain):
    payload = {"generated": "2026-10-07T00:00:00Z", "extensions": [{"name": "kit"}]}
    doc = s.sign_document(payload, s.DOMAIN_INDEX, chain["cat"], "cat-t", delegation=chain["cert"])
    assert set(doc) == {"payload", "key_id", "delegation", "sig"}
    assert s.verify_document(doc, s.DOMAIN_INDEX, roots=chain["roots"]) == payload


def test_document_domain_separation(chain):
    payload = {"revoked": []}
    doc = s.sign_document(payload, s.DOMAIN_INDEX, chain["cat"], "cat-t", delegation=chain["cert"])
    with pytest.raises(s.SigningError):
        s.verify_document(doc, s.DOMAIN_REVOCATION, roots=chain["roots"])
    assert s.DOMAIN_INDEX != s.DOMAIN_REVOCATION


def test_document_tampered_payload_refused(chain):
    doc = s.sign_document({"a": 1}, s.DOMAIN_INDEX, chain["cat"], "cat-t", delegation=chain["cert"])
    doc["payload"] = {"a": 2}
    with pytest.raises(s.SigningError):
        s.verify_document(doc, s.DOMAIN_INDEX, roots=chain["roots"])


def test_document_signed_by_root_directly(chain):
    doc = s.sign_document({"revoked": ["cat-t"]}, s.DOMAIN_REVOCATION, chain["root"], "root-t")
    assert "delegation" not in doc
    assert s.verify_document(doc, s.DOMAIN_REVOCATION, roots=chain["roots"]) == {"revoked": ["cat-t"]}


def test_document_by_revoked_working_key_refused(chain):
    doc = s.sign_document({"a": 1}, s.DOMAIN_INDEX, chain["cat"], "cat-t", delegation=chain["cert"])
    with pytest.raises(s.SigningError):
        s.verify_document(doc, s.DOMAIN_INDEX, roots=chain["roots"], revoked={"cat-t"})


def test_document_without_delegation_or_root_refused(chain):
    doc = s.sign_document({"a": 1}, s.DOMAIN_INDEX, chain["cat"], "cat-t")
    with pytest.raises(s.SigningError):
        s.verify_document(doc, s.DOMAIN_INDEX, roots=chain["roots"])


@pytest.mark.parametrize("bad", [None, [], {"payload": 1}, {"payload": {}, "key_id": 3, "sig": "x"}])
def test_malformed_document_refused(chain, bad):
    with pytest.raises(s.SigningError):
        s.verify_document(bad, s.DOMAIN_INDEX, roots=chain["roots"])
