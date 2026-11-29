"""THE CATALOGUE, body side (SPEC_extensions.md §9.6, 2026-10-07).

The body fetches a signed index from the Aedelgard catalogue, verifies it
against the shipped roots, validates every entry, and can install a reviewed
package. Installed packages arrive awaiting approval, like any import. A
signed recall list (checked at boot from the cache and daily from the web)
disables catalogue-installed extensions that were recalled.

``AEDELGARD_CATALOGUE=off`` means no network at all. The fetcher is
injectable: ``fetcher(url) -> bytes``.
"""
import hashlib
import io
import json
import os
import re
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from harness import ext_signing, extensions

_URL_RE = re.compile(r"^pkg/[A-Za-z0-9][A-Za-z0-9._-]*\.aedext$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_INDEX_MAX_BYTES = 1024 * 1024
_REVOKED_MAX_BYTES = 1024 * 1024
_TIMEOUT = 15


class CatalogueError(Exception):
    """Any failure talking to, or trusting, the catalogue."""


def base_url() -> str:
    return (os.environ.get("AEDELGARD_CATALOGUE_URL")
            or "https://aedelgard.com/catalogue").rstrip("/")


def _enabled() -> bool:
    return os.environ.get("AEDELGARD_CATALOGUE", "").lower() not in (
        "off", "0", "false", "no")


def _http_get(url, max_bytes):
    if not url.startswith("https://") and base_url().startswith("https://"):
        raise CatalogueError("the catalogue is only reachable over https")
    req = urllib.request.Request(url, headers={"User-Agent": "Aedelgard-Body"})
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT) as resp:
            data = resp.read(max_bytes + 1)
    except CatalogueError:
        raise
    except Exception as exc:
        raise CatalogueError(f"could not fetch {url}: {exc}") from exc
    if len(data) > max_bytes:
        raise CatalogueError(f"{url} is larger than {max_bytes} bytes")
    return data


def _fetch(url, fetcher, max_bytes):
    if not _enabled():
        raise CatalogueError("the catalogue is switched off")
    if fetcher is not None:
        try:
            data = fetcher(url)
        except CatalogueError:
            raise
        except Exception as exc:
            raise CatalogueError(f"could not fetch {url}: {exc}") from exc
        if len(data) > max_bytes:
            raise CatalogueError(f"{url} is larger than {max_bytes} bytes")
        return data
    return _http_get(url, max_bytes)


def _valid_entry(raw):
    if not isinstance(raw, dict):
        return None
    name = raw.get("name")
    if not isinstance(name, str) or not extensions._NAME_RE.match(name):
        return None
    version = raw.get("version")
    if not isinstance(version, str):
        return None
    title = raw.get("title", "")
    description = raw.get("description", "")
    kind = raw.get("kind")
    author = raw.get("author", "")
    reviewed = raw.get("reviewed", "")
    if not isinstance(kind, str):
        return None
    for value in (title, description, author, reviewed):
        if not isinstance(value, str):
            return None
    url = raw.get("url")
    if not isinstance(url, str) or ".." in url or not _URL_RE.match(url):
        return None
    size = raw.get("size")
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        return None
    sha256 = raw.get("sha256")
    if not isinstance(sha256, str) or not _SHA_RE.match(sha256):
        return None
    contents = raw.get("contents", {})
    if not isinstance(contents, dict):
        contents = {}
    return {
        "name": name,
        "version": version,
        "title": title,
        "description": description,
        "kind": kind,
        "author": author,
        "url": url,
        "size": size,
        "sha256": sha256,
        "reviewed": reviewed,
        "contents": contents,
    }


def _catalogue_dir(data_root) -> Path:
    return Path(data_root) / "catalogue"


def _write_raw(data_root, name, raw):
    d = _catalogue_dir(data_root)
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_bytes(raw)


def load_index(data_root, fetcher=None):
    raw = _fetch(f"{base_url()}/index.json", fetcher, _INDEX_MAX_BYTES)
    try:
        doc = json.loads(raw)
    except ValueError as exc:
        raise CatalogueError(f"the catalogue index is not valid JSON: {exc}") from exc
    try:
        payload = ext_signing.verify_document(doc, ext_signing.DOMAIN_INDEX)
    except ext_signing.SigningError as exc:
        raise CatalogueError(f"the catalogue index is not trusted: {exc}") from exc
    if not isinstance(payload, dict):
        raise CatalogueError("the catalogue index has no payload")
    entries = []
    for raw_entry in payload.get("extensions", []) or []:
        entry = _valid_entry(raw_entry)
        if entry is not None:
            entries.append(entry)
    _write_raw(data_root, "index.json", raw)
    records = {r["name"]: r for r in extensions.discover(data_root)}
    for entry in entries:
        rec = records.get(entry["name"])
        installed_version = (rec.get("version") or None) if rec else None
        entry["installed_version"] = installed_version
        entry["state"] = (rec.get("state") or "not_installed") if rec else "not_installed"
        entry["update_available"] = bool(
            installed_version and installed_version != entry["version"])
    return {"generated": payload.get("generated"), "extensions": entries}


def _read_installed(data_root) -> dict:
    path = _catalogue_dir(data_root) / "installed.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_installed(data_root, installed) -> None:
    d = _catalogue_dir(data_root)
    d.mkdir(parents=True, exist_ok=True)
    (d / "installed.json").write_text(
        json.dumps(installed, indent=2, sort_keys=True), encoding="utf-8")


def install(data_root, name, fetcher=None, replace=False, new_author=False):
    index = load_index(data_root, fetcher=fetcher)
    entry = None
    for candidate in index["extensions"]:
        if candidate["name"] == name:
            entry = candidate
            break
    if entry is None:
        raise CatalogueError(f"{name!r} is not in the catalogue")
    target = extensions.extensions_dir(data_root) / name
    if target.exists() and not replace:
        raise CatalogueError("already installed; update to replace it")
    blob = _fetch(f"{base_url()}/{entry['url']}", fetcher, extensions.AEDEXT_MAX_BYTES)
    if len(blob) != entry["size"]:
        raise CatalogueError("the package size does not match the catalogue")
    if hashlib.sha256(blob).hexdigest() != entry["sha256"]:
        raise CatalogueError("the package hash does not match the catalogue")
    try:
        status = ext_signing.package_status(blob)
    except ext_signing.SigningError as exc:
        raise CatalogueError(f"the package could not be verified: {exc}") from exc
    if status.get("reviewed") is not True:
        raise CatalogueError("the package carries no valid Aedelgard review")
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            meta = json.loads(z.read("AEDEXT.json"))
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as exc:
        raise CatalogueError(f"the package has no readable AEDEXT.json: {exc}") from exc
    if not isinstance(meta, dict):
        raise CatalogueError("the package has no readable AEDEXT.json")
    if meta.get("name") != entry["name"] or meta.get("version") != entry["version"]:
        raise CatalogueError("the package does not match the catalogue entry")
    try:
        extensions.import_aedext(data_root, blob, replace=replace, new_author=new_author)
    except extensions.ExtensionError as exc:
        raise CatalogueError(str(exc)) from exc
    installed = _read_installed(data_root)
    installed[name] = {
        "version": entry["version"],
        "sha256": entry["sha256"],
        "installed_at": datetime.now(timezone.utc).isoformat(),
    }
    _write_installed(data_root, installed)
    for rec in extensions.discover(data_root):
        if rec.get("name") == name:
            return rec
    return {"name": name}


def refresh_recalls(data_root, fetcher=None):
    if not _enabled():
        return {"checked": False, "disabled": [],
                "error": "the catalogue is switched off"}
    try:
        raw = _fetch(f"{base_url()}/revoked.json", fetcher, _REVOKED_MAX_BYTES)
        doc = json.loads(raw)
        payload = ext_signing.verify_document(
            doc, ext_signing.DOMAIN_REVOCATION, revoked=set())
    except Exception as exc:
        return {"checked": False, "disabled": [], "error": str(exc)}
    _write_raw(data_root, "revoked.json", raw)
    disabled = _apply_recalls(data_root, payload)
    return {"checked": True, "disabled": disabled, "error": ""}


def _apply_recalls(data_root, payload):
    if not isinstance(payload, dict):
        return []
    keys = {k for k in payload.get("keys", []) or [] if isinstance(k, str)}
    ext_signing.REVOKED_KEY_IDS.update(keys)
    installed = _read_installed(data_root)
    authors = extensions._read_authors(data_root)
    packages = payload.get("packages", []) or []
    disabled = []
    for rec in extensions.discover(data_root):
        if rec.get("state") != "enabled":
            continue
        name = rec.get("name")
        reason = None
        if name in installed:
            for p in packages:
                if not isinstance(p, dict) or p.get("name") != name:
                    continue
                version = p.get("version")
                if version and version != rec.get("version"):
                    continue
                reason = f"recalled by Aedelgard: {p.get('reason', '')}"
                break
        if reason is None:
            review_key = authors.get(name, {}).get("review_key_id") \
                if isinstance(authors.get(name), dict) else None
            if review_key in keys:
                reason = f"recalled by Aedelgard: its review key {review_key} was recalled"
        if reason:
            try:
                extensions.disable(data_root, name, reason=reason)
            except extensions.ExtensionError:
                continue
            disabled.append(name)
    return sorted(disabled)


def load_cached_recalls(data_root):
    path = _catalogue_dir(data_root) / "revoked.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        payload = ext_signing.verify_document(
            doc, ext_signing.DOMAIN_REVOCATION, revoked=set())
    except Exception:
        return set()
    if not isinstance(payload, dict):
        return set()
    keys = {k for k in payload.get("keys", []) or [] if isinstance(k, str)}
    ext_signing.REVOKED_KEY_IDS.update(keys)
    return keys
