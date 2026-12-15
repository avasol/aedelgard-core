"""THE RUNTIME — one checked Python for every body (SPEC_runtime.md §2, §3, §4.1).

The body fetches ONE pinned, checksummed CPython from our mirror, keeps it
read-only, and builds every project venv from it. Nothing here guesses at the
user's Python: the pinned interpreter is the only interpreter the drone trusts.

Stdlib only. Every text-mode open carries an explicit encoding (the repo guard
in tests/test_common_tongue.py sweeps for it).
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import platform as _platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

__all__ = [
    "RuntimeRefusal",
    "platform_key",
    "load_pins",
    "seed_dir",
    "seed_on_boot",
    "runtime_root",
    "status",
    "install",
    "interpreter",
    "version_dir",
    "remove",
    "venv_dir",
    "ensure_venv",
    "install_requirements",
    "venv_requirements_stale",
    "resolve_test_cmd",
    "forbidden_for_runner",
    "current",
    "is_python_named",
]

PINS_FILE = "runtime_pins.json"
MARKER = "runtime.json"
VENV_MARKER = "aedelgard-venv.json"
DOWNLOAD_TIMEOUT = 120
SANITY_TIMEOUT = 60
PIP_TIMEOUT = 600

# §7 The sealed seed (macOS): a sealed file is SEAL_HEADER + the exact pinned bytes.
SEAL_HEADER = b"AEDELGARD-SEED/1\n"
SEALED_SUFFIX = ".sealed"

# argv[0] spellings that mean "a Python interpreter".
_PYTHON_NAMES = {"python", "python3", "py", "python.exe"}
# ... plus any python3.<minor> (and its .exe on Windows).
_PYTHON_VERSIONED = re.compile(r"^python3\.\d+(\.exe)?$")


class RuntimeRefusal(Exception):
    """The runtime cannot be fetched, installed or used. Text is shown to the user."""


def is_python_named(argv0) -> bool:
    """True when an argv[0] names a Python interpreter — any path, any spelling."""
    name = os.path.basename(str(argv0)).lower()
    if not name:
        return False
    return name in _PYTHON_NAMES or bool(_PYTHON_VERSIONED.match(name))


# ── §2 fetch, verify, install ────────────────────────────────────────────────


def platform_key(sys_platform=None, machine=None) -> str | None:
    """Map this machine to one of the six pinned keys, or None if unsupported."""
    plat = (sys_platform if sys_platform is not None else sys.platform) or ""
    mach = (machine if machine is not None else _platform.machine()) or ""
    plat = plat.lower()
    mach = mach.lower()

    if mach in ("amd64", "x86_64", "x64"):
        arch = "x86_64"
    elif mach in ("arm64", "aarch64"):
        arch = "arm64"
    else:
        return None

    if plat.startswith("linux"):
        return "linux-x86_64" if arch == "x86_64" else "linux-aarch64"
    if plat.startswith("darwin"):
        return "darwin-x86_64" if arch == "x86_64" else "darwin-arm64"
    if plat.startswith("win"):
        return "windows-x86_64" if arch == "x86_64" else "windows-arm64"
    return None


def load_pins(path=None) -> dict:
    """Read runtime_pins.json (beside this module by default)."""
    p = Path(path) if path is not None else Path(__file__).resolve().parent / PINS_FILE
    with open(p, "r", encoding="utf-8") as fh:
        return json.load(fh)


def runtime_root(data_root) -> Path:
    return Path(data_root) / "runtime"


def _pin_for(pins, key):
    return (pins.get("platforms") or {}).get(key)


def seed_dir() -> Path | None:
    """The SEED dir shipped inside the package (SPEC_runtime_seed.md §2).

    ``$AEDELGARD_RUNTIME_SEED`` wins when set (returned even if it does not
    exist), else the frozen bundle's ``sys._MEIPASS/runtime_seed`` when that dir
    exists, else None. The seed is a local copy of bytes the Mind already pins;
    nothing here touches the network.
    """
    env = os.environ.get("AEDELGARD_RUNTIME_SEED")
    if env:
        return Path(env)
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", None)
        if base:
            candidate = Path(base) / "runtime_seed"
            if candidate.is_dir():
                return candidate
    return None


def _filename_for(pin) -> str:
    """The on-disk seed filename: an explicit pin ``filename``, else the unquoted
    basename of the pin's ``url`` (python-build-standalone encodes ``+`` as ``%2B``)."""
    name = pin.get("filename")
    if name:
        return name
    return urllib.parse.unquote(str(pin.get("url", "")).rsplit("/", 1)[-1])


def _seed_bytes(seed, filename, expected):
    """The seed file's bytes when it exists AND matches the pin, else None.

    A seed file with the wrong sha256 is NOT an error: it means the pin has moved
    past this Shell, so the caller falls back to the mirror.
    """
    if seed is None:
        return None
    path = Path(seed) / filename
    try:
        if path.is_file() and _sha256_file(path) == expected:
            with open(path, "rb") as fh:
                return fh.read()
    except OSError:
        return None

    try:
        sealed = Path(seed) / (filename + SEALED_SUFFIX)
        if not sealed.is_file():
            return None
        with open(sealed, "rb") as fh:
            raw = fh.read()
        if not raw.startswith(SEAL_HEADER):
            return None
        body = raw[len(SEAL_HEADER):]
        if hashlib.sha256(body).hexdigest() == expected:
            return body
    except OSError:
        return None
    return None


def _pinned_tools(pins) -> dict:
    """The pins' ``tools`` list as a ``{name: sha256}`` map (empty when none)."""
    return {t["name"]: t["sha256"] for t in (pins.get("tools") or [])}


def _pinned_kit(pins, key):
    """The pins' ``kit`` entries for ``key`` split into available and unavailable.

    Returns ``(available_entries, unavailable_names)``. An entry with an
    ``"unavailable"`` key goes to the names list; all others are available.
    """
    entries = (pins.get("kit") or {}).get(key, []) or []
    available = []
    unavailable = []
    for e in entries:
        if "unavailable" in e:
            unavailable.append(e.get("name"))
        else:
            available.append(e)
    return available, unavailable


def _marker_path(data_root, version) -> Path:
    return runtime_root(data_root) / version / MARKER


def _read_marker(data_root, version):
    try:
        with open(_marker_path(data_root, version), "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _installed_version(data_root, pins):
    """The version dir that is installed AND matches the pin, else None."""
    version = pins.get("version")
    if not version:
        return None
    marker = _read_marker(data_root, version)
    if not marker:
        return None
    key = marker.get("platform")
    pin = _pin_for(pins, key) if key else None
    if not pin or marker.get("sha256") != pin.get("sha256"):
        return None
    exe = runtime_root(data_root) / version / pin["exe"]
    if not exe.is_file():
        return None
    return version


def _exe_path(data_root, version, pins):
    """The interpreter path for an installed version, from its own marker."""
    marker = _read_marker(data_root, version)
    if not marker:
        return None
    rel = marker.get("exe")
    if not rel:
        key = marker.get("platform")
        pin = _pin_for(pins, key) if key else None
        rel = pin.get("exe") if pin else None
    if not rel:
        return None
    return runtime_root(data_root) / version / rel


def _installed_at(marker) -> float:
    """The marker's install time as a float epoch (missing/invalid → 0)."""
    try:
        return float(marker.get("installed_at", 0))
    except (TypeError, ValueError):
        return 0.0


def _installed_versions(data_root):
    """[(version, marker)] for every version dir carrying a valid marker,
    oldest install first (by the marker's installed_at, never by name)."""
    root = runtime_root(data_root)
    if not root.is_dir():
        return []
    out = []
    for p in root.iterdir():
        if not p.is_dir() or p.name.startswith("."):
            continue
        marker = _read_marker(data_root, p.name)
        if marker:
            out.append((p.name, marker))
    out.sort(key=lambda vm: _installed_at(vm[1]))
    return out


def status(data_root, pins=None, key=None) -> dict:
    """What the body has, what it is pinned to, and whether they agree."""
    pins = pins if pins is not None else load_pins()
    key = key if key is not None else platform_key()
    pinned_version = pins.get("version")
    pin = _pin_for(pins, key) if key else None
    supported = pin is not None

    installed_version = _installed_version(data_root, pins)
    installed = installed_version is not None

    exe = None
    path = None
    marker = None
    if installed:
        exe = str(_exe_path(data_root, installed_version, pins))
        path = str(runtime_root(data_root) / installed_version)
        marker = _read_marker(data_root, installed_version)

    marker_tools = (marker or {}).get("tools") or {}
    pinned_tools = _pinned_tools(pins)
    # `current` is additionally false when the pins carry tools and the marker's
    # tools map is not the pinned {name: sha256}: a body installed before the
    # seed change reinstalls cleanly into a fresh staging dir.
    if pinned_tools:
        current = bool(installed and installed_version == pinned_version
                       and marker_tools == pinned_tools)
    else:
        current = bool(installed and installed_version == pinned_version)

    # Kit fields
    marker_kit = (marker or {}).get("kit") or {}
    available_kit, pinned_unavailable = _pinned_kit(pins, key)
    if installed:
        kit_unavailable = (marker or {}).get("kit_unavailable") or []
    else:
        kit_unavailable = pinned_unavailable
    kit_names = sorted(marker_kit.keys()) if marker else []
    # kit_current is True when the pins carry no available kit for this key,
    # else it requires the installed marker's kit map to match the pinned one.
    if not available_kit:
        kit_current = True
    else:
        kit_current = bool(installed and marker_kit == {e["name"]: e["sha256"] for e in available_kit})

    return {
        "installed": installed,
        "version": installed_version,
        "exe": exe,
        "path": path,
        "pinned_version": pinned_version,
        "current": current,
        "platform": key,
        "supported": supported,
        "source": (marker or {}).get("source"),
        "tools": sorted(marker_tools) if marker else [],
        "kit": kit_names,
        "kit_current": kit_current,
        "kit_unavailable": kit_unavailable,
    }


def _default_fetch(url: str) -> bytes:
    """urllib with the body's trust store anchored, 120 s timeout."""
    try:
        from harness import tls_trust

        tls_trust.anchor_tls()
    except Exception:
        pass
    with urllib.request.urlopen(url, timeout=DOWNLOAD_TIMEOUT) as resp:
        return resp.read()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _rmtree(path: Path) -> None:
    """Remove a tree, restoring write bits first (the runtime is read-only)."""
    if not path.exists():
        return
    _restore_write_bits(path)
    shutil.rmtree(path, ignore_errors=True)


def _restore_write_bits(root: Path) -> None:
    """Give back write permission on every dir and file under root (bottom-up)."""
    if not root.exists():
        return
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        for name in filenames:
            p = Path(dirpath) / name
            try:
                if not p.is_symlink():
                    os.chmod(p, os.stat(p).st_mode | stat.S_IWUSR)
            except OSError:
                pass
        for name in dirnames:
            p = Path(dirpath) / name
            try:
                if not p.is_symlink():
                    os.chmod(p, os.stat(p).st_mode | stat.S_IWUSR)
            except OSError:
                pass
    try:
        os.chmod(root, os.stat(root).st_mode | stat.S_IWUSR)
    except OSError:
        pass


def _make_read_only(root: Path) -> None:
    """POSIX: strip write bits from every file and dir (bottom-up)."""
    if os.name == "nt":
        for dirpath, _dirnames, filenames in os.walk(root):
            for name in filenames:
                p = Path(dirpath) / name
                try:
                    os.chmod(p, stat.S_IREAD)
                except OSError:
                    pass
        return
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        for name in filenames:
            p = Path(dirpath) / name
            try:
                if not p.is_symlink():
                    os.chmod(p, os.stat(p).st_mode & ~0o222)
            except OSError:
                pass
        for name in dirnames:
            p = Path(dirpath) / name
            try:
                if not p.is_symlink():
                    os.chmod(p, os.stat(p).st_mode & ~0o222)
            except OSError:
                pass
    try:
        os.chmod(root, os.stat(root).st_mode & ~0o222)
    except OSError:
        pass


def _extract(blob: bytes, staging: Path) -> None:
    """Extract into staging with tarfile's data filter; refuse anything unsafe."""
    staging.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(fileobj=io.BytesIO(blob), mode="r:*") as tf:
            for member in tf.getmembers():
                name = member.name
                if name.startswith("/") or name.startswith("\\"):
                    raise RuntimeRefusal(f"The runtime archive has an absolute path: {name}")
                parts = name.replace("\\", "/").split("/")
                if ".." in parts:
                    raise RuntimeRefusal(f"The runtime archive escapes its tree: {name}")
                if member.isdev():
                    raise RuntimeRefusal(f"The runtime archive has a device file: {name}")
            tf.extractall(path=str(staging), filter="data")
    except RuntimeRefusal:
        _rmtree(staging)
        raise
    except (tarfile.FilterError, OSError) as exc:
        _rmtree(staging)
        raise RuntimeRefusal(f"The runtime archive was refused: {exc}") from exc


def _sanity_check(exe: Path, run) -> None:
    argv = [str(exe), "-I", "-c",
            "import sys, ssl, sqlite3, venv, ensurepip; print(sys.version)"]
    try:
        proc = run(argv, capture_output=True, text=True, timeout=SANITY_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeRefusal(f"The checked Python would not run: {exc}") from exc
    if proc.returncode != 0:
        out = (proc.stderr or proc.stdout or "").strip()
        first = out.splitlines()[0] if out else "no output"
        raise RuntimeRefusal(f"The checked Python failed its sanity check: {first}")


def _prune_old_versions(data_root, keep_version) -> None:
    """Keep the newest install and the one before it (by installed_at); remove the rest."""
    root = runtime_root(data_root)
    if not root.is_dir():
        return
    versions = _installed_versions(data_root)
    keep = {v for v, _ in versions[-2:]}
    keep.add(keep_version)
    for p in root.iterdir():
        if p.is_dir() and not p.name.startswith(".") and p.name not in keep:
            _rmtree(p)


def install(data_root, fetch=None, pins=None, key=None, run=subprocess.run, seed=None, with_kit=False) -> dict:
    """Fetch, verify, extract, sanity-check and install the pinned runtime.

    ``seed`` defaults to :func:`seed_dir`. For the runtime archive and for every
    tool wheel, in order: a seed file that matches its pin is used with no
    network; otherwise the bytes are fetched from the mirror. Tools are installed
    into the STAGING interpreter with ONE offline pip call.

    When ``with_kit`` is true, the pinned kit wheels for ``key`` are fetched from
    the mirror (the seed never holds them), sha-checked, written to
    ``<runtime_root>/.download/kit/``, and installed with ONE more offline pip
    call. The marker gains ``"kit"`` and ``"kit_unavailable"``.
    """
    pins = pins if pins is not None else load_pins()
    key = key if key is not None else platform_key()
    pin = _pin_for(pins, key) if key else None
    if not pin:
        raise RuntimeRefusal(f"No checked Python for {key} yet.")
    if seed is None:
        seed = seed_dir()

    version = pins["version"]
    root = runtime_root(data_root)

    st = status(data_root, pins=pins, key=key)
    if st["installed"] and st["current"] and (st["kit_current"] or not with_kit):
        return st

    fetch = fetch if fetch is not None else _default_fetch
    download_dir = root / ".download"
    download_dir.mkdir(parents=True, exist_ok=True)

    expected = pin["sha256"]
    source = "seed"
    blob = _seed_bytes(seed, _filename_for(pin), expected)
    if blob is None:
        source = "mirror"
        blob = fetch(pin["url"])
        got = hashlib.sha256(blob).hexdigest()
        if got != expected:
            raise RuntimeRefusal(
                f"The runtime download did not match its checksum "
                f"(expected {expected[:12]}, got {got[:12]})."
            )

    staging = root / f".staging-{version}"
    _rmtree(staging)
    _extract(blob, staging)

    exe = staging / pin["exe"]
    if not exe.is_file():
        _rmtree(staging)
        raise RuntimeRefusal(f"The runtime archive has no interpreter at {pin['exe']}.")

    try:
        _sanity_check(exe, run)
    except RuntimeRefusal:
        _rmtree(staging)
        raise

    tools = pins.get("tools") or []
    tool_hashes = {}
    if tools:
        wheels_dir = download_dir / "wheels"
        wheels_dir.mkdir(parents=True, exist_ok=True)
        wheel_paths = []
        for tool in tools:
            name = tool["name"]
            t_filename = _filename_for(tool)
            t_expected = tool["sha256"]
            wheel = _seed_bytes(seed, t_filename, t_expected)
            if wheel is None:
                wheel = fetch(tool["url"])
                got = hashlib.sha256(wheel).hexdigest()
                if got != t_expected:
                    _rmtree(staging)
                    raise RuntimeRefusal(
                        f"The drone tool {name} did not match its checksum "
                        f"(expected {t_expected[:12]}, got {got[:12]})."
                    )
            wheel_path = wheels_dir / t_filename
            with open(wheel_path, "wb") as fh:
                fh.write(wheel)
            wheel_paths.append(wheel_path)
            tool_hashes[name] = t_expected

        proc = run(
            [str(exe), "-I", "-m", "pip", "install", "--no-index", "--no-deps",
             "--disable-pip-version-check", "--no-input", *[str(p) for p in wheel_paths]],
            capture_output=True, text=True, timeout=PIP_TIMEOUT,
        )
        if getattr(proc, "returncode", 0) != 0:
            _rmtree(staging)
            output = ((proc.stderr or "") + (proc.stdout or "")).strip()
            last = output.splitlines()[-1] if output else "no output"
            raise RuntimeRefusal(f"Installing the drone tools failed: {last}")

    kit_hashes = {}
    kit_unavailable = []
    if with_kit:
        available, kit_unavailable = _pinned_kit(pins, key)
        if available:
            kit_dir = download_dir / "kit"
            kit_dir.mkdir(parents=True, exist_ok=True)
            kit_paths = []
            for entry in available:
                data = fetch(entry["url"])
                got = hashlib.sha256(data).hexdigest()
                if got != entry["sha256"]:
                    _rmtree(staging)
                    raise RuntimeRefusal(
                        f"The drone kit package {entry['name']} did not match its checksum "
                        f"(expected {entry['sha256'][:12]}, got {got[:12]})."
                    )
                path = kit_dir / entry["filename"]
                with open(path, "wb") as fh:
                    fh.write(data)
                kit_paths.append(path)
                kit_hashes[entry["name"]] = entry["sha256"]
            proc = run(
                [str(exe), "-I", "-m", "pip", "install", "--no-index", "--no-deps",
                 "--disable-pip-version-check", "--no-input", *[str(p) for p in kit_paths]],
                capture_output=True, text=True, timeout=PIP_TIMEOUT,
            )
            if getattr(proc, "returncode", 0) != 0:
                _rmtree(staging)
                output = ((proc.stderr or "") + (proc.stdout or "")).strip()
                last = output.splitlines()[-1] if output else "no output"
                raise RuntimeRefusal(f"Installing the drone kit failed: {last}")

    marker = {
        "version": version,
        "sha256": expected,
        "platform": key,
        "exe": pin["exe"],
        "source": source,
        "tools": tool_hashes,
        "kit": kit_hashes,
        "kit_unavailable": list(kit_unavailable),
        "installed_at": time.time(),
        "installed_at_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    with open(staging / MARKER, "w", encoding="utf-8") as fh:
        json.dump(marker, fh, indent=2)

    final = root / version
    _rmtree(final)
    os.replace(staging, final)

    _make_read_only(final)
    _prune_old_versions(data_root, version)

    return status(data_root, pins=pins, key=key)


def _no_network_fetch(url: str) -> bytes:
    """The boot-time fetch: the seed is the only source, never the network."""
    raise RuntimeRefusal("No network at boot.")


def seed_on_boot(data_root, pins=None, key=None, run=subprocess.run, seed=None) -> dict | None:
    """Install the runtime from the package seed at boot — NEVER the network.

    Returns None (does nothing) when the seed dir is None or missing, the
    platform is unsupported, the status is already current, or the seed holds no
    archive matching the pin. Otherwise calls :func:`install` with a fetch that
    refuses the network, and returns its status. A ``RuntimeRefusal`` is caught
    and returned as ``{"installed": False, "error": <text>}``, never raised.
    """
    pins = pins if pins is not None else load_pins()
    key = key if key is not None else platform_key()
    if seed is None:
        seed = seed_dir()
    if seed is None or not Path(seed).is_dir():
        return None
    pin = _pin_for(pins, key) if key else None
    if not pin:
        return None

    st = status(data_root, pins=pins, key=key)
    if st["installed"] and st["current"]:
        return None

    if _seed_bytes(seed, _filename_for(pin), pin["sha256"]) is None:
        return None

    try:
        return install(data_root, fetch=_no_network_fetch, pins=pins, key=key,
                       run=run, seed=seed)
    except RuntimeRefusal as exc:
        return {"installed": False, "error": str(exc)}


def interpreter(data_root) -> str | None:
    """The exe of the most recently INSTALLED runtime, else None."""
    versions = _installed_versions(data_root)
    if not versions:
        return None
    version, marker = versions[-1]
    rel = marker.get("exe")
    if not rel:
        return None
    exe = runtime_root(data_root) / version / rel
    return str(exe) if exe.is_file() else None


def version_dir(data_root) -> Path | None:
    """<runtime_root>/<version> of the interpreter()'s runtime, else None."""
    versions = _installed_versions(data_root)
    if not versions:
        return None
    version, marker = versions[-1]
    rel = marker.get("exe")
    if not rel:
        return None
    if not (runtime_root(data_root) / version / rel).is_file():
        return None
    return runtime_root(data_root) / version


def remove(data_root) -> None:
    """Delete the whole runtime root AND <data_root>/venvs (restoring write bits first)."""
    _rmtree(runtime_root(data_root))
    _rmtree(Path(data_root) / "venvs")


# ── §3 project venvs ─────────────────────────────────────────────────────────


def venv_dir(data_root, project) -> Path:
    """A stable venv path outside the project (and outside home-sensitive paths)."""
    real = os.path.realpath(str(project))
    digest = hashlib.sha256(real.encode("utf-8")).hexdigest()[:16]
    return Path(data_root) / "venvs" / digest


def _venv_python(venv: Path) -> Path:
    if os.name == "nt":
        return venv / "Scripts" / "python.exe"
    return venv / "bin" / "python"


def _venv_binds(data_root, venv: Path | None) -> list[str]:
    """The active venv (if any) plus the runtime version dir, as bind mounts."""
    binds = [str(venv)] if venv is not None else []
    vdir = version_dir(data_root)
    if vdir:
        binds.append(str(vdir))
    return binds


def _venv_home(venv: Path) -> str | None:
    cfg = venv / "pyvenv.cfg"
    try:
        with open(cfg, "r", encoding="utf-8") as fh:
            for line in fh:
                if line.strip().lower().startswith("home"):
                    _, _, value = line.partition("=")
                    return value.strip()
    except OSError:
        return None
    return None


def _heal_system_site(venv: Path) -> bool:
    """Heal an old venv so it sees the runtime's seeded pytest in base site-packages."""
    cfg = venv / "pyvenv.cfg"
    try:
        with open(cfg, "r", encoding="utf-8") as fh:
            lines = fh.readlines()
    except OSError:
        return False
    target = "include-system-site-packages=false"
    for i, line in enumerate(lines):
        if line.strip().lower().replace(" ", "") == target:
            lines[i] = "include-system-site-packages = true\n"
            try:
                with open(cfg, "w", encoding="utf-8") as fh:
                    fh.writelines(lines)
            except OSError:
                return False
            return True
    return False


def ensure_venv(data_root, project, run=subprocess.run) -> dict:
    """Create or reuse the project's venv, built on the CURRENT runtime."""
    exe = interpreter(data_root)
    if not exe:
        raise RuntimeRefusal("No checked Python is installed yet. Install it with /runtime install.")

    real = os.path.realpath(str(project))
    venv = venv_dir(data_root, project)
    runtime_dir = str(Path(exe).parent)

    created = False
    healed = False
    if venv.is_dir():
        home = _venv_home(venv)
        if home and os.path.realpath(home) == os.path.realpath(runtime_dir):
            healed = _heal_system_site(venv)  # reuse; an old venv learns to see the seed
        else:
            _rmtree(venv)
            created = True
    else:
        created = True

    if created:
        venv.parent.mkdir(parents=True, exist_ok=True)
        proc = run([exe, "-m", "venv", "--system-site-packages", str(venv)], capture_output=True, text=True)
        if getattr(proc, "returncode", 0) != 0:
            out = (proc.stderr or proc.stdout or "").strip()
            first = out.splitlines()[0] if out else "no output"
            raise RuntimeRefusal(f"Could not build the project venv: {first}")
        marker = {
            "project": real,
            "runtime_version": version_dir(data_root).name,
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        with open(venv / VENV_MARKER, "w", encoding="utf-8") as fh:
            json.dump(marker, fh, indent=2)

    return {"path": str(venv), "python": str(_venv_python(venv)), "created": created, "healed": healed}


def _read_venv_marker(venv: Path) -> dict:
    """The venv's marker JSON as a dict, or ``{}`` when missing, unreadable or odd."""
    try:
        with open(venv / VENV_MARKER, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _git_worktree_main_root(project: Path) -> Path | None:
    """The main repository root of a LINKED git worktree, else ``None``.

    A normal repo has a ``.git`` directory, so it never matches; a linked
    worktree has a ``.git`` FILE whose ``gitdir:`` line points into the main
    repo's ``.git`` directory (``.git/worktrees/<name>``). Malformed, empty or
    unreadable ``.git`` files simply mean "not a worktree" — never an exception.
    """
    project = Path(project)
    git_file = project / ".git"
    if not git_file.is_file():
        return None
    try:
        text = git_file.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None

    gitdir = None
    for line in text.splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip().lower() == "gitdir":
            gitdir = value.strip()
            break
    if not gitdir:
        return None

    gd = Path(gitdir)
    if not gd.is_absolute():
        gd = project / gd
    try:
        gd = gd.resolve()
    except OSError:
        return None

    common_git = None
    commondir = gd / "commondir"
    if commondir.is_file():
        try:
            raw = commondir.read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            raw = ""
        if raw:
            common_git = (gd / raw).resolve()
    if common_git is None and gd.parent.name == "worktrees" and gd.parent.parent.name == ".git":
        common_git = gd.parent.parent
    if common_git is None:
        return None
    if not (common_git.is_dir() and common_git.name == ".git" and common_git.parent.is_dir()):
        return None

    main_root = common_git.parent.resolve()
    if main_root == project.resolve():
        return None
    return main_root


def _requirements_file(project: Path) -> Path | None:
    for name in ("requirements.lock", "requirements.txt"):
        p = project / name
        if p.is_file():
            return p
    return None


def _requirements_are_hashed(path: Path) -> bool:
    """True if every real requirement line carries --hash= (continuations joined)."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = fh.read()
    except OSError:
        return False

    joined = raw.replace("\\\n", " ")
    lines = []
    for line in joined.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lines.append(stripped)
    if not lines:
        return False
    return all("--hash=" in line for line in lines)


def install_requirements(data_root, project, run=subprocess.run) -> dict:
    """The ONLY network step, and only when the user asks for it."""
    project = Path(project)
    req = _requirements_file(project)
    if req is None:
        return {"installed": False, "reason": "no requirements file"}

    venv = venv_dir(data_root, project)
    python = _venv_python(venv)
    hashed = _requirements_are_hashed(req)

    argv = [str(python), "-m", "pip", "install",
            "--disable-pip-version-check", "--no-input"]
    if hashed:
        argv.append("--require-hashes")
    argv += ["-r", str(req)]

    proc = run(argv, capture_output=True, text=True, cwd=str(project), timeout=PIP_TIMEOUT)
    output = (proc.stdout or "") + (proc.stderr or "")
    tail = "\n".join(output.strip().splitlines()[-20:])
    installed = getattr(proc, "returncode", 0) == 0
    if installed:
        _stamp_requirements(venv, req)
    return {
        "installed": installed,
        "hashed": hashed,
        "file": str(req),
        "output_tail": tail,
    }


def _stamp_requirements(venv: Path, req: Path) -> None:
    """Best-effort: record WHICH requirements file (and digest) this venv installed."""
    try:
        digest = _sha256_file(req)
    except OSError:
        return
    marker = _read_venv_marker(venv)
    marker["requirements_file"] = req.name
    marker["requirements_sha256"] = digest
    try:
        with open(venv / VENV_MARKER, "w", encoding="utf-8") as fh:
            json.dump(marker, fh, indent=2)
    except OSError:
        return


def _active_venv(data_root, project: Path) -> Path | None:
    """The venv that would run ``project``'s tests, if one exists on disk."""
    venv = venv_dir(data_root, project)
    if _venv_python(venv).is_file():
        return venv
    main_root = _git_worktree_main_root(project)
    if main_root is None:
        return None
    venv = venv_dir(data_root, main_root)
    return venv if _venv_python(venv).is_file() else None


def venv_requirements_stale(data_root, project) -> dict | None:
    """Facts about a managed venv whose installed requirements no longer match the file.

    ``None`` means there is nothing to warn about: no active venv, no
    requirements file, or a marker whose digest matches the current file.
    """
    project = Path(project)
    req = _requirements_file(project)
    if req is None:
        return None
    venv = _active_venv(data_root, project)
    if venv is None:
        return None
    recorded = _read_venv_marker(venv).get("requirements_sha256")
    try:
        current = _sha256_file(req)
    except OSError:
        return None
    if recorded == current:
        return None
    return {
        "venv": str(venv),
        "file": req.name,
        "recorded_sha256": recorded,
        "current_sha256": current,
    }


# ── §4.1 helpers for the drone ───────────────────────────────────────────────


def current(data_root) -> dict | None:
    """The installed runtime's facts: ``version``, ``interpreter`` and ``pin``.

    ``interpreter`` is exactly what :func:`interpreter` returns; ``pin`` is the
    sha256 the install marker recorded. ``None`` when nothing is installed.
    """
    exe = interpreter(data_root)
    if not exe:
        return None
    versions = _installed_versions(data_root)
    if not versions:
        return None
    version, marker = versions[-1]
    return {
        "version": version,
        "interpreter": exe,
        "pin": marker.get("sha256"),
    }


def _no_runtime_refusal() -> RuntimeRefusal:
    return RuntimeRefusal(
        "No checked Python is installed yet. Run /drone setup to install the "
        "runtime, then dispatch again.")


def resolve_test_cmd(data_root, project, argv):
    """(argv, kind, binds) — venv python, else runtime python, else refusal.

    A python-named ``argv[0]`` (any path, any spelling) maps to the project
    venv's Python when it exists, else to the installed runtime's interpreter.
    With neither, a ``RuntimeRefusal`` is raised naming the remedy: the host's
    Python is never consulted.
    """
    argv = list(argv)
    if not argv:
        return argv, "system", []
    if not is_python_named(argv[0]):
        return argv, "system", []

    project_path = Path(project)
    venv = venv_dir(data_root, project)
    venv_python = _venv_python(venv)
    if venv_python.is_file():
        return [str(venv_python)] + argv[1:], "venv", _venv_binds(data_root, venv)

    # A linked git worktree reuses its main repository's shared managed venv
    # instead of forcing a duplicate gigabyte venv per throwaway checkout.
    main_root = _git_worktree_main_root(project_path)
    if main_root is not None:
        main_venv = venv_dir(data_root, main_root)
        main_python = _venv_python(main_venv)
        if main_python.is_file():
            return [str(main_python)] + argv[1:], "venv", _venv_binds(data_root, main_venv)

    exe = interpreter(data_root)
    if exe:
        req = _requirements_file(project_path)
        if req is not None:
            target = main_root if main_root is not None else project
            raise RuntimeRefusal(
                f"This project declares its dependencies in {req.name} but has no "
                f"venv yet. Run /runtime venv {target} to build one shared venv from the "
                "checked Python, then dispatch again.")
        return [exe] + argv[1:], "runtime", _venv_binds(data_root, None)

    raise _no_runtime_refusal()


def forbidden_for_runner(data_root) -> list[str]:
    """Every existing entry of the data root except runtime and venvs."""
    root = Path(data_root)
    if not root.is_dir():
        return []
    return [str(p) for p in sorted(root.iterdir()) if p.name not in ("runtime", "venvs")]
