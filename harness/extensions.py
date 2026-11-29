"""EXTENSIONS (THE ANNEX) — phase 1, the declarative core.

See SPEC_extensions.md §4 (layout), §5 (what an extension can contribute),
§7 (lifecycle) and §11 (decisions). P1 is declarative only: a code extension is
recognised but marked failed with a plain message and never imported or run.

Stdlib only. Every public reader tolerates a missing ``extensions/`` folder and
never raises.
"""
import hashlib
import importlib.util
import io
import json
import logging
import os
import re
import shutil
import stat
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from harness import capabilities
from harness import edge_skins

log = logging.getLogger("aedelgard.extensions")


def _read_utf8(path) -> str:
    """Read a layer/extension text file as UTF-8, healing Windows-1252 bytes.

    A layer .md authored on Windows may carry 0x97 (em-dash) / 0x92 (smart
    quote); decoding those as cp1252 recovers the real glyphs instead of
    raising UnicodeDecodeError into the caller.
    """
    p = Path(path)
    try:
        return p.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raw = p.read_bytes()
        try:
            return raw.decode("cp1252")
        except UnicodeDecodeError:
            return raw.decode("utf-8", errors="replace")

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
_QUALIFIED_PART_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_TOOL_RE = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
_AT_RE = re.compile(r"^([0-9]{2}):([0-9]{2})$")
_DAYS = {"daily", "workdays"}
_KINDS = {"declarative", "code", "mcp", "channel", "skin"}
_TIERS = {"green", "yellow", "red"}
_HOOKS = {"on_boot", "on_turn_end", "on_goodnight", "on_termination"}
_PLATFORMS = ("windows", "macos", "linux")
_PLATFORM_SET = set(_PLATFORMS)
_SCOPES = {"mind", "body"}
_PERMISSIONS = {"palace_write"}

AEDEXT_FORMAT = 1
AEDEXT_MAX_BYTES = 10 * 1024 * 1024       # the packed .aedext
AEDEXT_MAX_UNPACKED = 20 * 1024 * 1024    # sum of file sizes inside
AEDEXT_MAX_FILES = 500

_SAFE_PART_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_WIN_DEVICES = ({"con", "prn", "aux", "nul"}
                | {f"com{i}" for i in range(1, 10)}
                | {f"lpt{i}" for i in range(1, 10)})


def _unsafe_part(part):
    """True if one path component is unsafe on any of the three OSes."""
    if not _SAFE_PART_RE.match(part) or part in (".", ".."):
        return True
    if part.endswith(".") or part.endswith(" "):
        return True
    if part.split(".")[0].lower() in _WIN_DEVICES:
        return True
    return False


class ExtensionError(Exception):
    """Raised by the lifecycle helpers (approve/disable) on bad input."""


def extensions_dir(data_root) -> Path:
    """The extensions folder under a data root."""
    return Path(data_root) / "extensions"


def builtin_dir() -> Path:
    """The folder of first-party extensions that ship inside the body."""
    return Path(__file__).resolve().parents[1] / "extensions_builtin"


def _builtin_state_path(data_root) -> Path:
    return extensions_dir(data_root) / "builtin.json"


def _read_builtin_state(data_root) -> dict:
    """Read builtin.json; a missing or unreadable file means no state."""
    try:
        data = json.loads(_builtin_state_path(data_root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_builtin_state(data_root, state: dict) -> None:
    """Write builtin.json atomically (temp file + os.replace)."""
    d = extensions_dir(data_root)
    d.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(d), prefix=".builtin-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, indent=2, sort_keys=True)
        os.replace(tmp, d / "builtin.json")
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def mark_builtin_seeded(data_root, name, h) -> None:
    """Record that ``name`` was seeded from the shipped copy at hash ``h``."""
    state = _read_builtin_state(data_root)
    entry = state.get(name)
    if not isinstance(entry, dict):
        entry = {}
    entry["seeded_hash"] = h
    entry.setdefault("removed", False)
    state[name] = entry
    _write_builtin_state(data_root, state)


def forget_builtin(data_root, name) -> None:
    """Mark a builtin as removed by the user, so seeding leaves it alone."""
    state = _read_builtin_state(data_root)
    entry = state.get(name)
    if not isinstance(entry, dict):
        entry = {}
    entry["removed"] = True
    state[name] = entry
    _write_builtin_state(data_root, state)


def _replace_package_files(dest: Path, src: Path) -> None:
    """Replace every package file in ``dest`` with the shipped copy.

    ``data/`` and ``local/`` are the user's state and are kept untouched.
    """
    for child in list(dest.iterdir()):
        if child.name in ("data", "local"):
            continue
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
        else:
            try:
                child.unlink()
            except OSError:
                pass
    for child in src.iterdir():
        if child.name in ("data", "local") or child.name == "__pycache__":
            continue
        target = dest / child.name
        if child.is_dir():
            shutil.copytree(child, target,
                            ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(child, target)


def seed_builtin(data_root, body=None) -> None:
    """Install and approve the first-party extensions that ship in the body.

    Never raises: each extension is handled on its own and failures are logged.
    """
    try:
        root = builtin_dir()
        if not root.is_dir():
            return
        state = _read_builtin_state(data_root)
        for child in sorted(root.iterdir(), key=lambda p: p.name):
            try:
                if not child.is_dir():
                    continue
                if not _NAME_RE.match(child.name):
                    continue
                if not (child / "extension.json").is_file():
                    continue
                name = child.name
                entry = state.get(name)
                if isinstance(entry, dict) and entry.get("removed"):
                    continue
                dest = extensions_dir(data_root) / name
                if not dest.exists():
                    shutil.copytree(child, dest,
                                    ignore=shutil.ignore_patterns("__pycache__"))
                    approve(data_root, name, body=body)
                    mark_builtin_seeded(data_root, name, extension_hash(dest))
                    continue
                installed = extension_hash(dest)
                shipped = extension_hash(child)
                if installed == shipped:
                    continue
                seeded = entry.get("seeded_hash") if isinstance(entry, dict) else None
                if installed == seeded:
                    _replace_package_files(dest, child)
                    trust = _read_trust(data_root)
                    was_enabled = (isinstance(trust.get(name), dict)
                                   and trust[name].get("enabled") is True)
                    if was_enabled:
                        approve(data_root, name, body=body)
                    mark_builtin_seeded(data_root, name, extension_hash(dest))
                # else: the user changed it — leave it alone.
            except Exception as exc:
                log.warning("builtin extension %s: seed skipped (%s)",
                            child.name, exc)
    except Exception as exc:
        log.warning("builtin extensions: seed skipped (%s)", exc)


def split_qualified(name):
    """Split ``'ext:recipe'`` into ``(ext, recipe)``; None when not qualified.

    Exactly one colon, both halves valid names. Never raises.
    """
    if not isinstance(name, str):
        return None
    if name.count(":") != 1:
        return None
    ext, local = name.split(":", 1)
    if not _NAME_RE.match(ext):
        return None
    if not _QUALIFIED_PART_RE.match(local):
        return None
    return ext, local


def _body(body, data_root) -> dict:
    """The body dict to act as; ``None`` means this body (lazy import)."""
    if body is None:
        from harness import body_identity
        return body_identity.body_info(data_root)
    return body


def _validate_platforms(value):
    """Validate a ``platforms`` declaration.

    Returns ``(platforms, error)``. Absent (``None``) means all three, in the
    canonical order windows, macos, linux. Anything else must be a non-empty
    list whose every item is one of the three.
    """
    if value is None:
        return list(_PLATFORMS), None
    if not isinstance(value, list) or not value:
        return [], "platforms must be a non-empty list"
    for item in value:
        if item not in _PLATFORM_SET:
            return [], f"unknown platform {item!r}"
    return [p for p in _PLATFORMS if p in value], None


def _validate_permissions(value):
    """Validate a ``permissions`` declaration.

    Returns ``(permissions, error)``. Absent (``None``) means none. Anything
    else must be a list whose every item is a known permission.
    """
    if value is None:
        return [], None
    if not isinstance(value, list):
        return [], "permissions must be a list of strings"
    for item in value:
        if item not in _PERMISSIONS:
            return [], f"unknown permission {item!r}"
    return list(value), None


def extension_hash(ext_dir) -> str:
    """Hex SHA-256 over the sorted (relative posix path, file hash) pairs.

    Every file under ``ext_dir`` counts except anything under ``data/`` or
    ``local/``. Each pair is fed as a ``path\\0filehash\\n`` line into one
    sha256.
    """
    ext_dir = Path(ext_dir)
    entries = []
    for p in ext_dir.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(ext_dir)
        if rel.parts and rel.parts[0] in ("data", "local"):
            continue
        if "__pycache__" in rel.parts or rel.suffix == ".pyc":
            continue
        entries.append((rel.as_posix(), p))
    entries.sort(key=lambda t: t[0])
    h = hashlib.sha256()
    for rel, p in entries:
        try:
            file_hash = hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError:
            continue
        h.update(f"{rel}\0{file_hash}\n".encode("utf-8"))
    return h.hexdigest()


def _read_trust(data_root) -> dict:
    """Read trust.json; a missing or unreadable file means no approvals."""
    path = extensions_dir(data_root) / "trust.json"
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_trust(data_root, trust: dict) -> None:
    """Write trust.json atomically (temp file + os.replace)."""
    d = extensions_dir(data_root)
    d.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(d), prefix=".trust-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(trust, fh, indent=2, sort_keys=True)
        os.replace(tmp, d / "trust.json")
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


_AUTHORS = "authors.json"


def _read_authors(data_root) -> dict:
    """Read authors.json; a missing or unreadable file means no pins."""
    path = extensions_dir(data_root) / _AUTHORS
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_authors(data_root, authors: dict) -> None:
    """Write authors.json atomically (temp file + os.replace)."""
    d = extensions_dir(data_root)
    d.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(d), prefix=".authors-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(authors, fh, indent=2, sort_keys=True)
        os.replace(tmp, d / _AUTHORS)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def author_key_path(data_root) -> Path:
    """The path of this mind's author key file."""
    return extensions_dir(data_root) / "author_key.json"


def _provenance(name, ext_hash, authors) -> dict:
    """The provenance record the Lodge shows for an extension."""
    pin = authors.get(name)
    if not isinstance(pin, dict):
        return {"imported": False, "signed": False, "author": None,
                "reviewed": False, "edited": False}
    key = pin.get("key")
    return {
        "imported": True,
        "signed": bool(key),
        "author": (pin.get("fingerprint") if key else None),
        "reviewed": bool(pin.get("reviewed")),
        "edited": bool(ext_hash) and ext_hash != pin.get("sha256"),
    }


def _placement_path(data_root) -> Path:
    return extensions_dir(data_root) / "placement.json"


def _read_placement(data_root) -> dict:
    """Read placement.json; a missing or unreadable file means no homes."""
    try:
        data = json.loads(_placement_path(data_root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_placement(data_root, placement: dict) -> None:
    """Write placement.json atomically (temp file + os.replace)."""
    d = extensions_dir(data_root)
    d.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(d), prefix=".placement-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(placement, fh, indent=2, sort_keys=True)
        os.replace(tmp, d / "placement.json")
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def placement(data_root) -> dict:
    """The mind-wide routine homes: ``{'<ext>/<routine id>': body_id}``."""
    return _read_placement(data_root)


def _layer_path(ext_dir: Path, rel):
    """Resolve a declared layer path, confined to ``ext_dir``.

    Returns the resolved Path, or None when the path is not a relative path
    that stays inside the extension folder (symlinks that resolve outside are
    refused too).
    """
    if not isinstance(rel, str) or not rel:
        return None
    if Path(rel).is_absolute():
        return None
    try:
        base = ext_dir.resolve()
        target = (ext_dir / rel).resolve()
    except OSError:
        return None
    if target != base and base not in target.parents:
        return None
    return target


def _validate_routines(ext_dir: Path, manifest: dict):
    """Validate routines.json against contributes.routines.

    Returns (routines_list, error). ``error`` is None when valid.
    """
    contributes = manifest.get("contributes")
    if not isinstance(contributes, dict):
        contributes = {}
    declared = contributes.get("routines")
    if not isinstance(declared, list):
        declared = []
    declared = [d for d in declared if isinstance(d, str)]

    routines_path = ext_dir / "routines.json"
    if not routines_path.exists() and not declared:
        return [], None

    try:
        raw = routines_path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, ValueError):
        return [], "routines.json is missing or not valid JSON"

    if not isinstance(data, list):
        return [], "routines.json must be a JSON list"

    seen = []
    for item in data:
        if not isinstance(item, dict):
            return [], "each routine must be a JSON object"
        rid = item.get("id")
        if not isinstance(rid, str) or not _NAME_RE.match(rid):
            return [], f"routine id {rid!r} is not a valid name"
        at = item.get("at")
        m = _AT_RE.match(at) if isinstance(at, str) else None
        if not m:
            return [], f"routine {rid!r} has an invalid 'at' time"
        hh, mm = int(m.group(1)), int(m.group(2))
        if not (0 <= hh <= 23 and 0 <= mm <= 59):
            return [], f"routine {rid!r} has an invalid 'at' time"
        if item.get("days") not in _DAYS:
            return [], f"routine {rid!r} has an invalid 'days' value"
        prompt = item.get("prompt")
        if not isinstance(prompt, str) or not prompt:
            return [], f"routine {rid!r} needs a non-empty prompt"
        scope = item.get("scope", "mind")
        if scope not in _SCOPES:
            return [], f"routine {rid!r} has an invalid 'scope' value"
        _, perr = _validate_platforms(item.get("platforms"))
        if perr:
            return [], f"routine {rid!r}: {perr}"
        seen.append(rid)

    for rid in seen:
        if rid not in declared:
            return [], f"routine {rid!r} is undeclared in contributes.routines"
    for rid in declared:
        if rid not in seen:
            return [], f"declared routine {rid!r} has no definition"

    return data, None


def _validate_code(ext_dir: Path, manifest: dict):
    """Validate the code-specific parts of a code extension.

    Returns an error string, or None when valid. Never imports extension code.
    """
    if not (ext_dir / "extension.py").is_file():
        return "a code extension needs extension.py"
    contributes = manifest.get("contributes")
    if not isinstance(contributes, dict):
        contributes = {}
    tools = contributes.get("tools")
    if not isinstance(tools, list):
        return "contributes.tools must be a list of strings"
    for tool in tools:
        if not isinstance(tool, str) or not _TOOL_RE.match(tool):
            return f"tool name {tool!r} is not a valid tool name"
    hooks = contributes.get("hooks")
    if not isinstance(hooks, list):
        return "contributes.hooks must be a list of strings"
    for hook in hooks:
        if hook not in _HOOKS:
            return f"unknown hook {hook!r}"
    requires = manifest.get("requires")
    if not isinstance(requires, list):
        return "requires must be a list of strings"
    for mod in requires:
        if not isinstance(mod, str):
            return f"required module {mod!r} is not a string"
        try:
            found = importlib.util.find_spec(mod)
        except Exception:
            found = None
        if found is None:
            return f"required module {mod!r} is not importable"
    return None


def _validate_mcp(ext_dir: Path, manifest: dict):
    """Validate the MCP-specific parts of an mcp extension.

    Returns an error string, or None when valid. Never starts the server.
    """
    if (ext_dir / "extension.py").is_file():
        return "an mcp extension must not contain extension.py"
    contributes = manifest.get("contributes")
    if not isinstance(contributes, dict):
        contributes = {}
    for key in ("tools", "hooks", "routes"):
        value = contributes.get(key)
        if value:
            return f"contributes.{key} need a code extension"
    mcp = contributes.get("mcp")
    if not isinstance(mcp, dict):
        return "an mcp extension needs contributes.mcp"
    server = mcp.get("server")
    target = _layer_path(ext_dir, server)
    if target is None:
        return f"declared mcp server path {server!r} escapes the extension folder"
    if not target.is_file():
        return f"declared mcp server file {server!r} is missing"
    tools = mcp.get("tools")
    if not isinstance(tools, dict) or not tools:
        return "contributes.mcp.tools must be a non-empty object"
    for tool, spec in tools.items():
        if not isinstance(tool, str) or not _TOOL_RE.match(tool):
            return f"mcp tool name {tool!r} is not a valid tool name"
        if not isinstance(spec, dict):
            return f"mcp tool {tool!r} must be an object"
        tier = spec.get("tier")
        if tier is not None and tier not in _TIERS:
            return f"mcp tool {tool!r} has an invalid tier {tier!r}"
        timeout = spec.get("timeout")
        if timeout is not None:
            if not isinstance(timeout, (int, float)) or isinstance(timeout, bool):
                return f"mcp tool {tool!r} has an invalid timeout"
            if not (1 <= timeout <= 300):
                return f"mcp tool {tool!r} has an invalid timeout"
    requires = manifest.get("requires")
    if not isinstance(requires, list):
        return "requires must be a list of strings"
    for mod in requires:
        if not isinstance(mod, str):
            return f"required module {mod!r} is not a string"
        try:
            found = importlib.util.find_spec(mod)
        except Exception:
            found = None
        if found is None:
            return f"required module {mod!r} is not importable"
    return None


def _validate_channel(ext_dir: Path, manifest: dict):
    """Validate the channel-specific parts of a channel extension.

    Modelled on ``_validate_mcp`` (SPEC_channels.md §4/§9): no ``extension.py``,
    no tools/hooks/routes, no ``contributes.mcp``, and a ``contributes.channel``
    dict with a ``server`` path confined to the extension folder and present.

    Returns an error string, or None when valid. Never starts the server.
    """
    if (ext_dir / "extension.py").is_file():
        return "a channel extension must not contain extension.py"
    contributes = manifest.get("contributes")
    if not isinstance(contributes, dict):
        contributes = {}
    for key in ("tools", "hooks", "routes"):
        value = contributes.get(key)
        if value:
            return f"contributes.{key} need a code extension"
    if contributes.get("mcp"):
        return "a channel extension must not declare contributes.mcp"
    channel = contributes.get("channel")
    if not isinstance(channel, dict):
        return "a channel extension needs contributes.channel"
    server = channel.get("server")
    target = _layer_path(ext_dir, server)
    if target is None:
        return f"declared channel server path {server!r} escapes the extension folder"
    if not target.is_file():
        return f"declared channel server file {server!r} is missing"
    return None


def _validate_skin(ext_dir: Path, manifest: dict):
    """Validate the skin-specific parts of a skin extension (SPEC_edge.md §5.3).

    A skin is data only: it carries ``contributes.skin`` (a folder confined to
    the extension) and nothing else. The skin folder itself is validated by the
    vendored widget's own ``build.py`` so the rules are identical.

    Returns an error string, or None when valid.
    """
    contributes = manifest.get("contributes")
    if not isinstance(contributes, dict):
        return "a skin extension carries only contributes.skin"
    for key, value in contributes.items():
        if key != "skin" and value:
            return "a skin extension carries only contributes.skin"
    rel = contributes.get("skin")
    target = _layer_path(ext_dir, rel)
    if target is None:
        return "declared skin path escapes the extension folder"
    if not target.is_dir():
        return "declared skin folder is missing"
    if (ext_dir / "extension.py").exists():
        return "a skin extension must not contain extension.py"
    try:
        for path in ext_dir.rglob("*"):
            if path.is_file() and path.name.lower().endswith(".svg"):
                return "a skin must not contain SVG"
    except OSError:
        pass
    try:
        edge_skins.load_build().load_skin(target)
    except edge_skins.load_build().SkinError as exc:
        return "skin: " + str(exc)
    except Exception as exc:
        return "skin: " + str(exc)
    return None


def _load_extension(ext_dir: Path, folder: str, trust: dict, body: dict,
                    placement: dict):
    """Validate one extension folder and build its JSON-safe record."""
    name = folder
    title = folder
    kind = ""
    version = ""
    description = ""
    contributes = {}
    prompt_tokens = 0
    error = None
    platforms = list(_PLATFORMS)
    routines = []
    permissions = []
    keyring_slots = []
    skin_info = None

    try:
        ext_hash = extension_hash(ext_dir)
    except OSError:
        ext_hash = ""

    if not _NAME_RE.match(folder):
        error = f"folder name {folder!r} is not a valid extension name"
    else:
        try:
            raw = (ext_dir / "extension.json").read_text(encoding="utf-8")
            manifest = json.loads(raw)
        except (OSError, ValueError):
            manifest = None
            error = "extension.json is missing or not valid JSON"
        if error is None and not isinstance(manifest, dict):
            error = "extension.json must be a JSON object"
        if error is None:
            mname = manifest.get("name")
            if mname != folder:
                error = f"manifest name {mname!r} does not match folder {folder!r}"
        if error is None:
            kind = manifest.get("kind")
            if kind not in _KINDS:
                error = f"unknown kind {kind!r}"
        if error is None:
            version = manifest.get("version")
            if not isinstance(version, str) or not version:
                error = "version must be a non-empty string"
        if error is None:
            platforms, perr = _validate_platforms(manifest.get("platforms"))
            if perr:
                error = perr
        if error is None:
            permissions, perm_err = _validate_permissions(manifest.get("permissions"))
            if perm_err:
                error = perm_err
        if error is None:
            title = manifest.get("title") or folder
            description = manifest.get("description") or ""
            contributes = manifest.get("contributes")
            if not isinstance(contributes, dict):
                contributes = {}
            layers = contributes.get("layers")
            if not isinstance(layers, list):
                layers = []
            for layer in layers:
                rel = layer.get("file") if isinstance(layer, dict) else None
                if not isinstance(rel, str) or not rel:
                    error = "a declared layer is missing its 'file'"
                    break
                target = _layer_path(ext_dir, rel)
                if target is None:
                    error = f"declared layer path {rel!r} escapes the extension folder"
                    break
                if not target.is_file():
                    error = f"declared layer file {rel!r} is missing"
                    break
                _, lperr = _validate_platforms(layer.get("platforms"))
                if lperr:
                    error = f"layer {rel!r}: {lperr}"
                    break
        if error is None:
            rdata, rerr = _validate_routines(ext_dir, manifest)
            if rerr:
                error = rerr
            else:
                routines = rdata
        if error is None:
            declared = manifest.get("keyring_slots", [])
            if kind in ("declarative", "skin"):
                if declared:
                    error = f"a {kind} extension cannot use keys"
            else:
                serr = capabilities.validate_slots(declared, kind=kind)
                if serr:
                    error = serr
                else:
                    keyring_slots = declared
        if error is None and kind == "declarative" and (ext_dir / "extension.py").exists():
            error = "a declarative extension must not contain extension.py"
        if error is None and kind == "declarative":
            contributes = manifest.get("contributes")
            if not isinstance(contributes, dict):
                contributes = {}
            for key in ("tools", "hooks", "routes"):
                value = contributes.get(key)
                if value:
                    error = f"contributes.{key} need a code extension"
                    break
        if error is None and kind == "code":
            error = _validate_code(ext_dir, manifest)
        if error is None and kind == "mcp":
            error = _validate_mcp(ext_dir, manifest)
        if error is None and kind == "channel":
            error = _validate_channel(ext_dir, manifest)
        if error is None and kind == "skin":
            if (ext_dir / "routines.json").exists():
                error = "a skin extension carries only contributes.skin"
            else:
                error = _validate_skin(ext_dir, manifest)
        if error is None:
            # prompt weight is reported even when not enabled
            layers = contributes.get("layers") or []
            for layer in layers:
                rel = layer.get("file") if isinstance(layer, dict) else None
                target = _layer_path(ext_dir, rel)
                if target is None:
                    continue
                try:
                    text = _read_utf8(target)
                except (OSError, KeyError, TypeError):
                    continue
                prompt_tokens += len(text) // 4
        if error is None and kind == "skin":
            try:
                skin = edge_skins.load_build().load_skin(
                    _layer_path(ext_dir, contributes.get("skin")))
                skin_info = {
                    "id": skin.get("id"),
                    "name": skin.get("name"),
                    "version": skin.get("version"),
                }
            except Exception:
                skin_info = None

    if error is not None:
        state = "failed"
    elif body.get("os") not in platforms:
        state = "not_for_this_body"
    elif kind in ("code", "mcp", "channel"):
        entry = trust.get(folder)
        if not isinstance(entry, dict):
            state = "awaiting_approval"
        elif entry.get("sha256") != ext_hash:
            state = "awaiting_approval"
            error = "code changed since approval — approve again"
        elif entry.get("enabled") is True:
            state = "enabled"
        else:
            state = "disabled"
            reason = entry.get("disabled_reason")
            if isinstance(reason, str) and reason:
                error = reason
    else:
        entry = trust.get(folder)
        if not isinstance(entry, dict):
            state = "awaiting_approval"
        elif kind == "skin" and entry.get("sha256") != ext_hash:
            state = "awaiting_approval"
            error = "skin changed since approval — approve again"
        elif entry.get("enabled") is not True:
            state = "disabled"
            reason = entry.get("disabled_reason")
            if isinstance(reason, str) and reason:
                error = reason
        else:
            state = "enabled"

    enabled_here = state == "enabled"
    dormant = (capabilities.missing({"keyring_slots": keyring_slots},
                                    capabilities.present())
               if enabled_here else [])
    routine_rows = []
    for item in routines:
        if not isinstance(item, dict):
            continue
        rid = item.get("id")
        scope = item.get("scope", "mind")
        rplatforms, _ = _validate_platforms(item.get("platforms"))
        home = placement.get(f"{folder}/{rid}")
        if not isinstance(home, str):
            home = None
        platform_ok = body.get("os") in rplatforms
        fires_here = bool(enabled_here and platform_ok
                          and (scope == "body" or home == body.get("body_id")))
        routine_rows.append({
            "id": rid,
            "at": item.get("at"),
            "days": item.get("days"),
            "scope": scope,
            "platforms": rplatforms,
            "home": home,
            "fires_here": fires_here,
        })

    return {
        "name": name,
        "title": title,
        "kind": kind,
        "version": version,
        "description": description,
        "hash": ext_hash,
        "state": state,
        "error": error or "",
        "contributes": contributes,
        "prompt_tokens": prompt_tokens,
        "platforms": platforms,
        "routines": routine_rows,
        "permissions": permissions,
        "keyring_slots": keyring_slots,
        "dormant": dormant,
        "recipes": _folder_stems(ext_dir / "commands", ".json"),
        "skills": _folder_stems(ext_dir / "skills", ".md"),
        "skin": skin_info,
    }


def _folder_stems(folder: Path, suffix: str) -> list:
    """Sorted stems of ``folder/*<suffix>``; empty when the folder is absent."""
    try:
        if not folder.is_dir():
            return []
        return sorted(p.stem for p in folder.glob(f"*{suffix}") if p.is_file())
    except OSError:
        return []


def discover(data_root, body=None) -> list:
    """One JSON-safe record per subfolder that contains extension.json."""
    try:
        root = extensions_dir(data_root)
        if not root.is_dir():
            return []
        body = _body(body, data_root)
        trust = _read_trust(data_root)
        placement = _read_placement(data_root)
        authors = _read_authors(data_root)
        records = []
        for child in sorted(root.iterdir(), key=lambda p: p.name):
            if not child.is_dir():
                continue
            if child.name.startswith("."):
                continue
            if not (child / "extension.json").is_file():
                continue
            try:
                rec = _load_extension(child, child.name, trust, body,
                                      placement)
            except Exception as exc:  # never fatal
                rec = {
                    "name": child.name,
                    "title": child.name,
                    "kind": "",
                    "version": "",
                    "description": "",
                    "hash": "",
                    "state": "failed",
                    "error": str(exc),
                    "contributes": {},
                    "prompt_tokens": 0,
                    "platforms": list(_PLATFORMS),
                    "routines": [],
                    "permissions": [],
                    "keyring_slots": [],
                    "dormant": [],
                    "skin": None,
                }
            rec["provenance"] = _provenance(rec["name"], rec.get("hash") or "",
                                            authors)
            records.append(rec)
        return records
    except Exception:
        return []


def _find_manifest_dir(data_root, name):
    """Return the extension folder for ``name`` if it holds a manifest."""
    d = extensions_dir(data_root) / name
    if d.is_dir() and (d / "extension.json").is_file():
        return d
    return None


def approve(data_root, name, body=None) -> None:
    """Approve an extension by name, writing trust.json.

    After writing trust, this body claims home for each of the extension's
    mind-scope routines that has no home yet and can run on this body's OS.
    """
    d = _find_manifest_dir(data_root, name)
    if d is None:
        raise ExtensionError(f"no extension named {name!r} with a manifest")
    body = _body(body, data_root)
    trust = _read_trust(data_root)
    trust[name] = {
        "sha256": extension_hash(d),
        "approved_at": datetime.now(timezone.utc).isoformat(),
        "enabled": True,
    }
    _write_trust(data_root, trust)

    try:
        manifest = json.loads((d / "extension.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    routines_data, rerr = _validate_routines(d, manifest)
    if rerr:
        return
    placement = _read_placement(data_root)
    changed = False
    for item in routines_data:
        if not isinstance(item, dict):
            continue
        if item.get("scope", "mind") != "mind":
            continue
        rid = item.get("id")
        key = f"{name}/{rid}"
        if key in placement:
            continue
        rplatforms, perr = _validate_platforms(item.get("platforms"))
        if perr or body.get("os") not in rplatforms:
            continue
        placement[key] = body.get("body_id")
        changed = True
    if changed:
        _write_placement(data_root, placement)


def disable(data_root, name, body=None, reason="") -> None:
    """Disable an extension, keeping its trust entry."""
    d = _find_manifest_dir(data_root, name)
    if d is None:
        raise ExtensionError(f"no extension named {name!r} with a manifest")
    trust = _read_trust(data_root)
    entry = trust.get(name)
    if not isinstance(entry, dict):
        entry = {"sha256": extension_hash(d), "approved_at": "", "enabled": False}
    else:
        entry = dict(entry)
        entry["enabled"] = False
    if reason:
        entry["disabled_reason"] = reason
    else:
        entry.pop("disabled_reason", None)
    trust[name] = entry
    _write_trust(data_root, trust)


def set_home(data_root, name, routine_id, body=None) -> None:
    """Make this body the home of a mind-scope routine.

    Raises ``ExtensionError`` when the extension or routine does not exist, or
    when the routine's platforms exclude this body's OS.
    """
    d = _find_manifest_dir(data_root, name)
    if d is None:
        raise ExtensionError(f"no extension named {name!r} with a manifest")
    body = _body(body, data_root)
    try:
        manifest = json.loads((d / "extension.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ExtensionError(f"extension {name!r} has no readable manifest")
    routines_data, rerr = _validate_routines(d, manifest)
    if rerr:
        raise ExtensionError(f"extension {name!r} is not valid: {rerr}")
    routine = None
    for item in routines_data:
        if isinstance(item, dict) and item.get("id") == routine_id:
            routine = item
            break
    if routine is None:
        raise ExtensionError(f"no routine {routine_id!r} in extension {name!r}")
    rplatforms, perr = _validate_platforms(routine.get("platforms"))
    if perr or body.get("os") not in rplatforms:
        raise ExtensionError(
            f"routine {routine_id!r} cannot run on this body's OS")
    placement = _read_placement(data_root)
    placement[f"{name}/{routine_id}"] = body.get("body_id")
    _write_placement(data_root, placement)


def channel_home(data_root, name):
    """The body id that runs channel extension ``name``, or None."""
    home = _read_placement(data_root).get(f"{name}/channel")
    return home if isinstance(home, str) else None


def claim_channel_home(data_root, name, body=None):
    """Claim home for a channel extension, only when it has none yet."""
    body = _body(body, data_root)
    placement = _read_placement(data_root)
    key = f"{name}/channel"
    if key in placement:
        return
    placement[key] = body.get("body_id")
    _write_placement(data_root, placement)


def set_channel_home(data_root, name, body=None) -> None:
    """Make this body the home of a channel extension (explicit move).

    Raises ``ExtensionError`` when there is no channel extension of that name.
    """
    d = _find_manifest_dir(data_root, name)
    if d is None:
        raise ExtensionError(f"no extension named {name!r} with a manifest")
    try:
        manifest = json.loads((d / "extension.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ExtensionError(f"extension {name!r} has no readable manifest")
    if not isinstance(manifest, dict) or manifest.get("kind") != "channel":
        raise ExtensionError(f"extension {name!r} is not a channel extension")
    body = _body(body, data_root)
    placement = _read_placement(data_root)
    placement[f"{name}/channel"] = body.get("body_id")
    _write_placement(data_root, placement)


def _enabled_records(data_root, body=None):
    return [e for e in discover(data_root, body=body) if e["state"] == "enabled"]


def enabled_code(data_root, body=None) -> list:
    """Enabled code, mcp and channel extensions on this body: name order, never raises."""
    try:
        body = _body(body, data_root)
        out = []
        for rec in discover(data_root, body=body):
            if rec["state"] != "enabled" or rec["kind"] not in ("code", "mcp", "channel"):
                continue
            ext_dir = extensions_dir(data_root) / rec["name"]
            try:
                manifest = json.loads(
                    (ext_dir / "extension.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            out.append({
                "name": rec["name"],
                "kind": rec["kind"],
                "path": str(ext_dir),
                "hash": rec["hash"],
                "manifest": manifest,
            })
        return out
    except Exception:
        return []


def layers_text(data_root, body=None) -> str:
    """The prompt-layer block for every enabled extension, in name order."""
    try:
        body = _body(body, data_root)
        blocks = []
        for rec in _enabled_records(data_root, body):
            ext_dir = extensions_dir(data_root) / rec["name"]
            sections = []
            for layer in rec["contributes"].get("layers") or []:
                try:
                    rel, title = layer["file"], layer.get("title") or ""
                except (KeyError, TypeError):
                    continue
                lplatforms, perr = _validate_platforms(layer.get("platforms"))
                if perr or body.get("os") not in lplatforms:
                    continue
                target = _layer_path(ext_dir, rel)
                if target is None:
                    continue
                try:
                    text = _read_utf8(target).strip()
                except OSError:
                    continue
                if text:
                    sections.append(f"## {title}\n\n{text}")
            if sections:
                blocks.append(f"# Extension — {rec['title']}\n\n" + "\n\n".join(sections))
        return "\n\n".join(blocks)
    except Exception:
        return ""


def routines(data_root, body=None) -> list:
    """Routines that fire HERE, of enabled extensions: name order, file order."""
    try:
        body = _body(body, data_root)
        out = []
        for rec in _enabled_records(data_root, body):
            if rec.get("dormant"):
                continue
            ext_dir = extensions_dir(data_root) / rec["name"]
            path = ext_dir / "routines.json"
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(data, list):
                continue
            rows = {r.get("id"): r for r in rec.get("routines", [])}
            for item in data:
                if not isinstance(item, dict):
                    continue
                rid = item.get("id")
                row = rows.get(rid)
                if row is None or not row.get("fires_here"):
                    continue
                out.append({
                    "ext": rec["name"],
                    "id": rid,
                    "at": item.get("at"),
                    "days": item.get("days"),
                    "prompt": item.get("prompt"),
                    "scope": row.get("scope", "mind"),
                })
        return out
    except Exception:
        return []


def recipe_dirs(data_root, body=None) -> list:
    """(name, Path) for enabled extensions that have a commands/ folder."""
    try:
        out = []
        for rec in _enabled_records(data_root, body):
            commands = extensions_dir(data_root) / rec["name"] / "commands"
            if commands.is_dir():
                out.append((rec["name"], commands))
        return out
    except Exception:
        return []


def extension_command_dir(data_root, ext, body=None):
    """The commands/ Path of an enabled extension, or None."""
    try:
        if not isinstance(ext, str) or not _NAME_RE.match(ext):
            return None
        for rec in _enabled_records(data_root, body):
            if rec["name"] != ext:
                continue
            ext_dir = extensions_dir(data_root) / ext
            commands = _layer_path(ext_dir, "commands")
            return commands if commands is not None and commands.is_dir() else None
        return None
    except Exception:
        return None


def extension_recipe_index(data_root, body=None) -> list:
    """One dict per recipe of every enabled extension, name order."""
    try:
        from harness import reflex_arc
    except Exception:
        return []
    out = []
    try:
        for rec in _enabled_records(data_root, body):
            ext = rec["name"]
            ext_dir = extensions_dir(data_root) / ext
            commands = _layer_path(ext_dir, "commands")
            if commands is None or not commands.is_dir():
                continue
            for f in sorted(commands.glob("*.json")):
                if _layer_path(ext_dir, f"commands/{f.name}") is None:
                    continue
                try:
                    recipe = reflex_arc.load_recipe(commands, f.stem)
                except reflex_arc.RecipeError:
                    continue
                except Exception:
                    continue
                out.append({
                    "name": f"{ext}:{f.stem}",
                    "ext": ext,
                    "purpose": str(recipe.get("purpose", "") or ""),
                    "success": str(recipe.get("success", "") or ""),
                    "stale": recipe_is_stale(data_root, ext, recipe),
                })
    except Exception:
        return out
    return out


def _stale_path(data_root, ext) -> Path:
    return extensions_dir(data_root) / ext / "local" / "stale.json"


def _read_stale(data_root, ext) -> dict:
    try:
        data = json.loads(_stale_path(data_root, ext).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def recipe_is_stale(data_root, ext, recipe) -> bool:
    """True when the recipe is marked stale for the current extension hash."""
    try:
        if isinstance(recipe, str):
            name = recipe
        elif isinstance(recipe, dict):
            name = recipe.get("name")
        else:
            return False
        if not isinstance(name, str):
            return False
        ext_dir = extensions_dir(data_root) / ext
        stored = _read_stale(data_root, ext)
        if stored.get("hash") != extension_hash(ext_dir):
            return False
        return name in (stored.get("recipes") or [])
    except Exception:
        return False


def mark_recipe_stale(data_root, ext, recipe) -> None:
    """Mark a recipe stale in the extension's unhashed local/stale.json."""
    try:
        name = recipe if isinstance(recipe, str) else (
            recipe.get("name") if isinstance(recipe, dict) else None)
        if not isinstance(name, str):
            return
        ext_dir = extensions_dir(data_root) / ext
        current = extension_hash(ext_dir)
        stored = _read_stale(data_root, ext)
        if stored.get("hash") == current:
            names = set(stored.get("recipes") or [])
        else:
            names = set()
        names.add(name)
        path = _stale_path(data_root, ext)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({"hash": current, "recipes": sorted(names)}, indent=2) + "\n",
            encoding="utf-8")
    except Exception:
        return


def extension_skills(data_root, body=None) -> list:
    """One dict per skill of every enabled extension, name order."""
    out = []
    try:
        for rec in _enabled_records(data_root, body):
            if rec.get("dormant"):
                continue
            ext = rec["name"]
            ext_dir = extensions_dir(data_root) / ext
            skills = _layer_path(ext_dir, "skills")
            if skills is None or not skills.is_dir():
                continue
            for f in sorted(skills.glob("*.md")):
                if _layer_path(ext_dir, f"skills/{f.name}") is None:
                    continue
                stem = f.stem
                if stem.startswith("DRAFT_"):
                    continue
                if not _QUALIFIED_PART_RE.match(stem):
                    continue
                try:
                    if f.stat().st_size > 65536:
                        continue
                except OSError:
                    continue
                out.append({
                    "name": f"{ext}:{stem}",
                    "ext": ext,
                    "slug": stem,
                    "path": f,
                    "version": rec.get("version", ""),
                })
    except Exception:
        return out
    return out


def _aedext_files(ext_dir):
    """(relposix, Path) for every file that counts toward the extension hash."""
    ext_dir = Path(ext_dir)
    entries = []
    for p in ext_dir.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(ext_dir)
        if rel.parts and rel.parts[0] in ("data", "local"):
            continue
        if "__pycache__" in rel.parts or rel.suffix == ".pyc":
            continue
        entries.append((rel.as_posix(), p))
    entries.sort(key=lambda t: t[0])
    return entries


def export_aedext(data_root, name, sign=False) -> bytes:
    """Pack an extension into an .aedext (zip) and return the bytes."""
    d = _find_manifest_dir(data_root, name)
    if d is None:
        raise ExtensionError(f"no extension named {name!r} with a manifest")
    try:
        manifest = json.loads((d / "extension.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ExtensionError(f"extension {name!r} has no readable manifest")
    if not isinstance(manifest, dict):
        raise ExtensionError(f"extension {name!r} has no readable manifest")
    files = _aedext_files(d)
    meta = {
        "format": AEDEXT_FORMAT,
        "name": manifest.get("name"),
        "version": manifest.get("version"),
        "kind": manifest.get("kind"),
        "sha256": extension_hash(d),
        "files": len(files),
        "signatures": [],
    }
    if sign:
        from harness import ext_signing
        meta["signatures"] = [
            ext_signing.sign_author(
                meta, ext_signing.author_key(author_key_path(data_root)))
        ]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("AEDEXT.json", json.dumps(meta, indent=2, sort_keys=True))
        for rel, p in files:
            z.writestr(f"payload/{rel}", p.read_bytes())
    return buf.getvalue()


def import_aedext(data_root, blob, replace=False, new_author=False) -> dict:
    """Import an .aedext. Hostile input: every refusal raises ExtensionError."""
    if len(blob) > AEDEXT_MAX_BYTES:
        raise ExtensionError(
            f"package is larger than {AEDEXT_MAX_BYTES // (1024 * 1024)} MB")
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile:
        raise ExtensionError("not an .aedext package")

    with z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        if len(infos) > AEDEXT_MAX_FILES + 1:
            raise ExtensionError("package has too many files")
        if sum(i.file_size for i in infos) > AEDEXT_MAX_UNPACKED:
            raise ExtensionError("package unpacks to too much data")

        meta_info = None
        for i in infos:
            if i.filename == "AEDEXT.json":
                meta_info = i
                break
        if meta_info is None:
            raise ExtensionError("package has no AEDEXT.json")
        try:
            meta = json.loads(z.read(meta_info))
        except (ValueError, OSError):
            raise ExtensionError("package has no readable AEDEXT.json")
        if not isinstance(meta, dict):
            raise ExtensionError("package has no readable AEDEXT.json")
        if meta.get("format") != AEDEXT_FORMAT:
            raise ExtensionError("unknown package format")
        name = meta.get("name")
        if not isinstance(name, str) or not _NAME_RE.match(name):
            raise ExtensionError("package has a bad extension name")
        if not isinstance(meta.get("sha256"), str):
            raise ExtensionError("package declares no hash")

        from harness import ext_signing
        try:
            sig_status = ext_signing.verify(meta)
        except ext_signing.SigningError as exc:
            raise ExtensionError(f"signature check failed: {exc}")
        authors = _read_authors(data_root)
        pin = authors.get(name) if isinstance(authors.get(name), dict) else None
        pinned_key = pin.get("key") if pin else None
        if pinned_key and sig_status["author"] != pinned_key and not new_author:
            new_fp = sig_status["fingerprint"] or "unsigned"
            old_fp = pin.get("fingerprint") or "?"
            raise ExtensionError(
                f"this package is by a different author ({new_fp}) than the one this mind knows for {name!r} ({old_fp}); "
                "it is not an update. Accept the new author explicitly to install it.")

        # §13.7: in-process code may only come from this mind (signed with its
        # author key) or be reviewed by Aedelgard. Anyone else's code must come
        # as an MCP extension, which runs as a separate program.
        pkg_manifest_info = None
        for i in infos:
            if i.filename == "payload/extension.json":
                pkg_manifest_info = i
                break
        if pkg_manifest_info is not None:
            try:
                pkg_manifest = json.loads(z.read(pkg_manifest_info))
            except (ValueError, OSError):
                pkg_manifest = None
            if isinstance(pkg_manifest, dict) and pkg_manifest.get("kind") in ("code", "channel"):
                own_pub = None
                key_path = author_key_path(data_root)
                if key_path.exists():
                    try:
                        own_pub = ext_signing.load_key(key_path)["public"]
                    except ext_signing.SigningError:
                        own_pub = None

                def _norm_pub(p):
                    try:
                        return ext_signing.encode_pub(ext_signing.decode_pub(p))
                    except ext_signing.SigningError:
                        return None

                accepted = sig_status["reviewed"] is True
                if (not accepted and own_pub is not None
                        and sig_status["author"] is not None):
                    accepted = _norm_pub(sig_status["author"]) == _norm_pub(own_pub)
                if not accepted:
                    raise ExtensionError(
                        "This extension's code would run inside the body, so it can only come from you "
                        "(signed with this mind's author key) or be reviewed by Aedelgard. Anyone else's "
                        "tools must come as an MCP extension, which runs as a separate program.")

        payload = []
        seen = set()
        seen_fold = set()
        for i in infos:
            if i is meta_info:
                continue
            n = i.filename
            if "\\" in n or n.startswith("/") or not n.startswith("payload/"):
                raise ExtensionError("package contains an unsafe path")
            if ":" in n:
                raise ExtensionError("package contains an unsafe path")
            parts = n.split("/")
            if any(part in ("", ".", "..") for part in parts):
                raise ExtensionError("package contains an unsafe path")
            rel = n[len("payload/"):]
            rparts = rel.split("/")
            if any(_unsafe_part(p) for p in rparts):
                raise ExtensionError("package contains an unsafe path")
            if rparts[0].lower().rstrip(". ") in ("data", "local"):
                raise ExtensionError("package ships state")
            if (any(p.lower() == "__pycache__" for p in rparts)
                    or rel.lower().endswith(".pyc")):
                raise ExtensionError("package ships caches")
            if stat.S_ISLNK(i.external_attr >> 16):
                raise ExtensionError("package contains a symlink")
            if rel.lower() in seen_fold:
                raise ExtensionError("package contains a duplicate path")
            seen_fold.add(rel.lower())
            seen.add(rel)
            payload.append((rel, i))

        if "extension.json" not in seen:
            raise ExtensionError("package has no extension.json")

        edir = extensions_dir(data_root)
        edir.mkdir(parents=True, exist_ok=True)
        target = edir / name
        if target.exists() and not replace:
            raise ExtensionError(f"an extension named {name!r} is already installed")

        tmp = Path(tempfile.mkdtemp(dir=str(edir), prefix=".import-"))
        try:
            for rel, info in payload:
                dest = tmp.joinpath(*rel.split("/"))
                dest.parent.mkdir(parents=True, exist_ok=True)
                if tmp.resolve() not in dest.resolve().parents:
                    raise ExtensionError("package contains an unsafe path")
                dest.write_bytes(z.read(info))
            try:
                manifest = json.loads(
                    (tmp / "extension.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                raise ExtensionError("package has no readable extension.json")
            if not isinstance(manifest, dict):
                raise ExtensionError("package has no readable extension.json")
            if (manifest.get("name") != name
                    or manifest.get("version") != meta.get("version")):
                raise ExtensionError("manifest does not match the package")
            if extension_hash(tmp) != meta["sha256"]:
                raise ExtensionError(
                    "the files do not match the hash the package declares; "
                    "it was altered")
            if target.exists():
                old = edir / f".old-{name}-{os.getpid()}"
                os.replace(target, old)
                moved = []
                try:
                    for keep in ("data", "local"):
                        if (old / keep).is_dir():
                            shutil.move(str(old / keep), str(tmp / keep))
                            moved.append(keep)
                    os.replace(tmp, target)
                except BaseException:
                    for keep in moved:
                        if (tmp / keep).exists() and not (old / keep).exists():
                            shutil.move(str(tmp / keep), str(old / keep))
                    if not target.exists():
                        os.replace(old, target)
                    raise
                shutil.rmtree(old, ignore_errors=True)
            else:
                os.replace(tmp, target)
        except BaseException as exc:
            shutil.rmtree(tmp, ignore_errors=True)
            if isinstance(exc, ExtensionError):
                raise
            raise ExtensionError(f"import failed: {exc}")

    trust = _read_trust(data_root)
    if name in trust:
        del trust[name]
        _write_trust(data_root, trust)

    if sig_status["author"] or not pinned_key or new_author:
        authors[name] = {"key": sig_status["author"],
                         "fingerprint": sig_status["fingerprint"],
                         "reviewed": sig_status["reviewed"],
                         "review_key_id": sig_status["review_key_id"],
                         "sha256": meta["sha256"],
                         "version": meta.get("version")}
        _write_authors(data_root, authors)

    for rec in discover(data_root):
        if rec.get("name") == name:
            return rec
    return {"name": name}
