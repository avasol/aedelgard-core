"""THE CATALOGUE, body side (SPEC_extensions.md §9.6, 2026-10-07). Planner-written, protected.

harness/ext_catalogue.py:
  * load_index: fetch <base>/index.json, verify it as a signed document (DOMAIN_INDEX)
    against the shipped roots, validate every entry, annotate install state.
  * install: re-load the index, download the entry's package from the SAME base,
    check size + sha256 against the index, require a valid Aedelgard review whose
    name/version match the entry, then import it. It arrives awaiting approval.
  * refresh_recalls: fetch <base>/revoked.json (DOMAIN_REVOCATION), cache the signed
    document, put recalled key ids into ext_signing.REVOKED_KEY_IDS, and disable
    installed extensions that are recalled (by name+version, by name, or whose review
    key was recalled), with the reason shown.
  * load_cached_recalls: re-verify the cached recall list at boot (no network).
  * AEDELGARD_CATALOGUE=off: no network at all.
The fetcher is injectable: fetcher(url) -> bytes.
"""
import hashlib
import io
import json
import zipfile

import pytest

from harness import ext_catalogue as cat
from harness import ext_signing as s
from harness import extensions as ex

BASE = "https://catalogue.test/catalogue"


@pytest.fixture(autouse=True)
def chain(monkeypatch):
    root, work = s.generate_key(), s.generate_key()
    roots = {"root-t": root["public"]}
    cert = s.make_delegation(root, "root-t", "cat-t", work["public"], issued="2026-10-07T00:00:00Z")
    monkeypatch.setattr(s, "CATALOGUE_ROOTS", roots)
    monkeypatch.setattr(s, "REVOKED_KEY_IDS", set())
    monkeypatch.setenv("AEDELGARD_CATALOGUE_URL", BASE)
    monkeypatch.delenv("AEDELGARD_CATALOGUE", raising=False)
    return {"root": root, "work": work, "cert": cert}


def _make_ext(root, name="kit", version="1.0.0"):
    d = root / "extensions" / name
    (d / "layers").mkdir(parents=True, exist_ok=True)
    (d / "layers" / "main.md").write_text(f"Layer of {name} {version}.\n", encoding="utf-8")
    man = {"name": name, "version": version, "title": name.title(), "description": "d",
           "kind": "declarative", "body_min": "0.0.0",
           "contributes": {"layers": [{"file": "layers/main.md", "title": "Main"}],
                           "routines": [], "tools": [], "routes": [], "hooks": []},
           "keyring_slots": [], "requires": []}
    (d / "extension.json").write_text(json.dumps(man), encoding="utf-8")
    return d


def _reviewed_pkg(tmp_path, chain, name="kit", version="1.0.0", review=True):
    src = tmp_path / ("src-" + name + version)
    _make_ext(src, name, version)
    author = s.generate_key()
    blob = s.sign_package(ex.export_aedext(src, name), author)
    if not review:
        return blob
    zin = zipfile.ZipFile(io.BytesIO(blob))
    meta = json.loads(zin.read("AEDEXT.json"))
    meta["signatures"].append(s.sign_review(meta, author["public"], chain["work"], "cat-t",
                                            delegation=chain["cert"]))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("AEDEXT.json", json.dumps(meta, indent=2, sort_keys=True))
        for i in zin.infolist():
            if i.filename != "AEDEXT.json":
                z.writestr(i.filename, zin.read(i))
    return out.getvalue()


def _entry(blob, name="kit", version="1.0.0", **over):
    e = {"name": name, "version": version, "title": name.title(), "description": "d",
         "kind": "declarative", "author": "aaaa-bbbb-cccc-dddd",
         "url": f"pkg/{name}-{version}.aedext", "size": len(blob),
         "sha256": hashlib.sha256(blob).hexdigest(), "reviewed": "2026-10-07",
         "contents": {"layers": ["Main"], "skills": [], "recipes": [], "routines": []}}
    e.update(over)
    return e


def _index(chain, entries):
    return json.dumps(s.sign_document({"format": 1, "generated": "2026-10-07T00:00:00Z",
                                       "extensions": entries},
                                      s.DOMAIN_INDEX, chain["work"], "cat-t",
                                      delegation=chain["cert"])).encode()


def _recalls(chain, keys=(), packages=(), signer="work"):
    payload = {"format": 1, "generated": "2026-10-07T00:00:00Z",
               "keys": list(keys), "packages": list(packages)}
    if signer == "root":
        doc = s.sign_document(payload, s.DOMAIN_REVOCATION, chain["root"], "root-t")
    else:
        doc = s.sign_document(payload, s.DOMAIN_REVOCATION, chain["work"], "cat-t",
                              delegation=chain["cert"])
    return json.dumps(doc).encode()


class Web:
    def __init__(self, files):
        self.files = dict(files)
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        if url not in self.files:
            raise cat.CatalogueError(f"404 {url}")
        return self.files[url]


# ── the index ─────────────────────────────────────────────────────────

def test_base_url_default_and_override(monkeypatch):
    assert cat.base_url() == BASE
    monkeypatch.delenv("AEDELGARD_CATALOGUE_URL")
    assert cat.base_url() == "https://aedelgard.com/catalogue"


def test_load_index_verifies_and_annotates(tmp_path, chain):
    blob = _reviewed_pkg(tmp_path, chain)
    web = Web({f"{BASE}/index.json": _index(chain, [_entry(blob)])})
    res = cat.load_index(tmp_path, fetcher=web)
    assert web.calls == [f"{BASE}/index.json"]
    [e] = res["extensions"]
    assert e["name"] == "kit" and e["installed_version"] is None and e["state"] == "not_installed"
    assert res["generated"] == "2026-10-07T00:00:00Z"
    assert (tmp_path / "catalogue" / "index.json").is_file()


def test_load_index_refuses_bad_signature(tmp_path, chain):
    blob = _reviewed_pkg(tmp_path, chain)
    doc = json.loads(_index(chain, [_entry(blob)]))
    doc["payload"]["extensions"][0]["sha256"] = "0" * 64
    web = Web({f"{BASE}/index.json": json.dumps(doc).encode()})
    with pytest.raises(cat.CatalogueError):
        cat.load_index(tmp_path, fetcher=web)


@pytest.mark.parametrize("over", [
    {"url": "https://evil.example/x.aedext"}, {"url": "../x.aedext"}, {"url": "pkg/../x.aedext"},
    {"url": "pkg/x.zip"}, {"name": "../kit"}, {"sha256": "xyz"}, {"size": -1}, {"version": 3}])
def test_bad_entries_are_dropped(tmp_path, chain, over):
    blob = _reviewed_pkg(tmp_path, chain)
    web = Web({f"{BASE}/index.json": _index(chain, [_entry(blob, **over), _entry(blob, name="good")])})
    names = [e["name"] for e in cat.load_index(tmp_path, fetcher=web)["extensions"]]
    assert names == ["good"]


def test_load_index_marks_installed_and_updates(tmp_path, chain):
    blob = _reviewed_pkg(tmp_path, chain, version="1.1.0")
    _make_ext(tmp_path, "kit", "1.0.0")
    web = Web({f"{BASE}/index.json": _index(chain, [_entry(blob, version="1.1.0")])})
    [e] = cat.load_index(tmp_path, fetcher=web)["extensions"]
    assert e["installed_version"] == "1.0.0" and e["update_available"] is True
    assert e["state"] == "awaiting_approval"


def test_off_switch_means_no_network(tmp_path, chain, monkeypatch):
    monkeypatch.setenv("AEDELGARD_CATALOGUE", "off")
    web = Web({})
    with pytest.raises(cat.CatalogueError):
        cat.load_index(tmp_path, fetcher=web)
    assert web.calls == []
    assert cat.refresh_recalls(tmp_path, fetcher=web)["checked"] is False
    assert web.calls == []


# ── install ───────────────────────────────────────────────────────────

def test_install_imports_awaiting_approval(tmp_path, chain):
    blob = _reviewed_pkg(tmp_path, chain)
    e = _entry(blob)
    web = Web({f"{BASE}/index.json": _index(chain, [e]), f"{BASE}/{e['url']}": blob})
    rec = cat.install(tmp_path, "kit", fetcher=web)
    assert rec["name"] == "kit" and rec["state"] == "awaiting_approval"
    assert (tmp_path / "extensions" / "kit" / "extension.json").is_file()
    inst = json.loads((tmp_path / "catalogue" / "installed.json").read_text())
    assert inst["kit"]["version"] == "1.0.0" and inst["kit"]["sha256"] == e["sha256"]


def test_install_refuses_sha_mismatch(tmp_path, chain):
    blob = _reviewed_pkg(tmp_path, chain)
    other = _reviewed_pkg(tmp_path, chain, version="1.0.0")
    e = _entry(blob)
    web = Web({f"{BASE}/index.json": _index(chain, [e]), f"{BASE}/{e['url']}": other})
    with pytest.raises(cat.CatalogueError):
        cat.install(tmp_path, "kit", fetcher=web)
    assert not (tmp_path / "extensions" / "kit").exists()


def test_install_refuses_unreviewed_package(tmp_path, chain):
    blob = _reviewed_pkg(tmp_path, chain, review=False)
    e = _entry(blob)
    web = Web({f"{BASE}/index.json": _index(chain, [e]), f"{BASE}/{e['url']}": blob})
    with pytest.raises(cat.CatalogueError) as exc:
        cat.install(tmp_path, "kit", fetcher=web)
    assert "review" in str(exc.value)
    assert not (tmp_path / "extensions" / "kit").exists()


def test_install_refuses_package_not_matching_entry(tmp_path, chain):
    blob = _reviewed_pkg(tmp_path, chain, name="other")
    e = _entry(blob, name="kit")
    web = Web({f"{BASE}/index.json": _index(chain, [e]), f"{BASE}/{e['url']}": blob})
    with pytest.raises(cat.CatalogueError):
        cat.install(tmp_path, "kit", fetcher=web)


def test_install_unknown_name(tmp_path, chain):
    web = Web({f"{BASE}/index.json": _index(chain, [])})
    with pytest.raises(cat.CatalogueError):
        cat.install(tmp_path, "kit", fetcher=web)


def test_install_existing_needs_replace(tmp_path, chain):
    blob = _reviewed_pkg(tmp_path, chain, version="1.1.0")
    _make_ext(tmp_path, "kit", "1.0.0")
    e = _entry(blob, version="1.1.0")
    web = Web({f"{BASE}/index.json": _index(chain, [e]), f"{BASE}/{e['url']}": blob})
    with pytest.raises(cat.CatalogueError):
        cat.install(tmp_path, "kit", fetcher=web)
    rec = cat.install(tmp_path, "kit", fetcher=web, replace=True)
    assert rec["version"] == "1.1.0" and rec["state"] == "awaiting_approval"


# ── recalls ───────────────────────────────────────────────────────────

def _installed(tmp_path, chain, name="kit", version="1.0.0"):
    blob = _reviewed_pkg(tmp_path, chain, name=name, version=version)
    e = _entry(blob, name=name, version=version)
    web = Web({f"{BASE}/index.json": _index(chain, [e]), f"{BASE}/{e['url']}": blob})
    cat.install(tmp_path, name, fetcher=web)
    ex.approve(tmp_path, name)
    return e


def _state(root, name):
    return {r["name"]: r for r in ex.discover(root)}[name]


def test_recall_by_name_and_version_disables_with_reason(tmp_path, chain):
    _installed(tmp_path, chain)
    web = Web({f"{BASE}/revoked.json": _recalls(chain, packages=[
        {"name": "kit", "version": "1.0.0", "reason": "leaks prompts"}])})
    res = cat.refresh_recalls(tmp_path, fetcher=web)
    assert res["checked"] is True and res["disabled"] == ["kit"]
    st = _state(tmp_path, "kit")
    assert st["state"] == "disabled" and "leaks prompts" in st["error"]
    assert (tmp_path / "catalogue" / "revoked.json").is_file()


def test_recall_other_version_leaves_it(tmp_path, chain):
    _installed(tmp_path, chain)
    web = Web({f"{BASE}/revoked.json": _recalls(chain, packages=[
        {"name": "kit", "version": "0.9.0", "reason": "old"}])})
    assert cat.refresh_recalls(tmp_path, fetcher=web)["disabled"] == []
    assert _state(tmp_path, "kit")["state"] == "enabled"


def test_recall_by_name_only_hits_any_version(tmp_path, chain):
    _installed(tmp_path, chain)
    web = Web({f"{BASE}/revoked.json": _recalls(chain, packages=[{"name": "kit", "reason": "all"}])})
    assert cat.refresh_recalls(tmp_path, fetcher=web)["disabled"] == ["kit"]


def test_recall_of_review_key(tmp_path, chain):
    _installed(tmp_path, chain)
    web = Web({f"{BASE}/revoked.json": _recalls(chain, keys=["cat-t"], signer="root")})
    res = cat.refresh_recalls(tmp_path, fetcher=web)
    assert res["disabled"] == ["kit"]
    assert "cat-t" in s.REVOKED_KEY_IDS
    assert "recalled" in _state(tmp_path, "kit")["error"]


def test_recall_does_not_touch_hand_made_extensions(tmp_path, chain):
    _make_ext(tmp_path, "kit")
    ex.approve(tmp_path, "kit")
    web = Web({f"{BASE}/revoked.json": _recalls(chain, packages=[{"name": "kit", "reason": "x"}])})
    assert cat.refresh_recalls(tmp_path, fetcher=web)["disabled"] == []
    assert _state(tmp_path, "kit")["state"] == "enabled"


def test_bad_recall_signature_changes_nothing(tmp_path, chain):
    _installed(tmp_path, chain)
    doc = json.loads(_recalls(chain, packages=[{"name": "kit", "reason": "x"}]))
    doc["payload"]["packages"][0]["name"] = "other"
    web = Web({f"{BASE}/revoked.json": json.dumps(doc).encode()})
    res = cat.refresh_recalls(tmp_path, fetcher=web)
    assert res["checked"] is False and res["error"]
    assert _state(tmp_path, "kit")["state"] == "enabled"


def test_network_failure_is_reported_not_raised(tmp_path, chain):
    res = cat.refresh_recalls(tmp_path, fetcher=Web({}))
    assert res["checked"] is False and res["error"]


def test_cached_recalls_load_at_boot(tmp_path, chain, monkeypatch):
    _installed(tmp_path, chain)
    web = Web({f"{BASE}/revoked.json": _recalls(chain, keys=["cat-t"], signer="root")})
    cat.refresh_recalls(tmp_path, fetcher=web)
    monkeypatch.setattr(s, "REVOKED_KEY_IDS", set())
    assert cat.load_cached_recalls(tmp_path) == {"cat-t"}
    assert "cat-t" in s.REVOKED_KEY_IDS
    (tmp_path / "catalogue" / "revoked.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(s, "REVOKED_KEY_IDS", set())
    assert cat.load_cached_recalls(tmp_path) == set()


# ── review fix: an update by a different author is never silent ─────────

def test_update_by_a_different_author_needs_explicit_consent(tmp_path, chain):
    _installed(tmp_path, chain)                       # v1.0.0 by author A (pinned)
    blob = _reviewed_pkg(tmp_path, chain, version="1.1.0")   # author B
    e = _entry(blob, version="1.1.0")
    web = Web({f"{BASE}/index.json": _index(chain, [e]), f"{BASE}/{e['url']}": blob})
    with pytest.raises(cat.CatalogueError) as exc:
        cat.install(tmp_path, "kit", fetcher=web, replace=True)
    assert "different author" in str(exc.value)
    assert _state(tmp_path, "kit")["version"] == "1.0.0"
    rec = cat.install(tmp_path, "kit", fetcher=web, replace=True, new_author=True)
    assert rec["version"] == "1.1.0"
