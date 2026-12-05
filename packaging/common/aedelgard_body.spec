# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the Aedelgard body — one self-contained executable.

Bundles the harness + Tower UI + default config/soul + the ChromaDB embedding
model, so a double-clicked app needs no Python, no pip, and no network on first
mine. Reused by every platform's CI build (Linux AppImage, mac .dmg, win .msi);
only the outer packaging differs.

Build:  pyinstaller packaging/common/aedelgard_body.spec --noconfirm
Output: dist/aedelgard-body  (onedir — fast start, easy to wrap in AppDir/.app)
"""
import os
import sys
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

ROOT = os.path.abspath(os.getcwd())

# ── Vendor overlay: restated-fact date deliberator (LIVING-MEMORY) ──────────
# Mirrors galadriel-public's Dockerfile overlay (garden 801496c). PyInstaller
# freezes the INSTALLED mempalace, so we patch site-packages BEFORE Analysis
# collects it. Verified by substance: the marker string must exist in the
# destination after the copy, or the build dies here.
_kg_patch = os.path.join(ROOT, "vendor", "mempalace_patches", "knowledge_graph.py")
if os.path.isfile(_kg_patch):
    import mempalace as _mp, shutil as _sh
    _kg_dst = os.path.join(os.path.dirname(_mp.__file__), "knowledge_graph.py")
    _sh.copyfile(_kg_patch, _kg_dst)
    with open(_kg_dst, encoding="utf-8") as _f:
        assert "LIVING-MEMORY" in _f.read(), "kg deliberator overlay copy failed"
    print("mempalace patched (restated-fact deliberator) at", _kg_dst)
else:
    raise SystemExit("vendor/mempalace_patches/knowledge_graph.py missing - refuse to freeze an unpatched mempalace")

# ── Vendor overlay: speaker-aware boundary chunking (convo_miner, LIVING-MEMORY)
# Same overlay the Dockerfile applies. Stock mempalace 3.8.0 sliced a turn with
# a hard chunk_size guillotine, cutting words/contractions mid-token and
# dropping the speaker prefix from continuation drawers. Verified by substance:
# the marker string must exist in the destination after the copy, or the build
# dies here (S005 — a green check that never inspected what it froze).
_convo_patch = os.path.join(ROOT, "vendor", "mempalace_patches", "convo_miner.py")
if os.path.isfile(_convo_patch):
    import mempalace as _mp2, shutil as _sh2
    _convo_dst = os.path.join(os.path.dirname(_mp2.__file__), "convo_miner.py")
    _sh2.copyfile(_convo_patch, _convo_dst)
    with open(_convo_dst, encoding="utf-8") as _f:
        assert "LIVING-MEMORY" in _f.read(), "convo_miner overlay copy failed"
    print("mempalace patched (speaker-aware chunking) at", _convo_dst)
else:
    raise SystemExit(
        "vendor/mempalace_patches/convo_miner.py missing - refuse to freeze a guillotine chunker"
    )

# Data: ship the UI, the default soul/config, and (if present) the ONNX model.
datas = [
    (os.path.join(ROOT, "tower", "templates"), "tower/templates"),
    (os.path.join(ROOT, "tower", "static"), "tower/static"),
    (os.path.join(ROOT, "config"), "config"),
    (os.path.join(ROOT, "main.py"), "."),
]
# Bake the release version into the bundle so the RUNNING body knows itself
# (tray menu, /api/health). BODY_VERSION is set by the EC2 build driver.
_ver_file = os.path.join(ROOT, "build_version.txt")
with open(_ver_file, "w") as _vf:
    _vf.write(os.environ.get("BODY_VERSION", "0.0.0").strip() + "\n")
datas.append((_ver_file, "."))
# THE CRIER: the curated release notes ride inside the package, so the body
# can announce its own update with zero network and zero new exposure.
_whatsnew = os.path.join(ROOT, "packaging", "common", "whatsnew.json")
if os.path.isfile(_whatsnew):
    datas.append((_whatsnew, "packaging/common"))

_onnx = os.path.join(ROOT, "packaging", "common", "onnx_models")
if os.path.isdir(_onnx):
    datas.append((_onnx, "packaging/common/onnx_models"))
# App icon (rendered keystone mark) — used for the native pywebview window on
# Linux and as a bundled fallback; Windows/mac take their icon from the exe/.app.
_icondir = os.path.join(ROOT, "packaging", "common", "icon_render")
if os.path.isdir(_icondir):
    datas.append((_icondir, "packaging/common/icon_render"))

# THE RUNTIME SEED (SPEC_runtime_seed.md §4): the pinned CPython archive and the
# drone-tool wheels ride inside the package as DATA-only bytes, staged by
# packaging/runtime_seed.py before PyInstaller. With AEDELGARD_REQUIRE_SEED=1 the
# spec REFUSES to freeze a Shell without its seed.
_seed = os.path.join(ROOT, "build", "runtime_seed")
if os.environ.get("AEDELGARD_REQUIRE_SEED") == "1":
    if not os.path.isdir(_seed) or not os.listdir(_seed):
        raise SystemExit(
            "AEDELGARD_REQUIRE_SEED=1 but " + _seed + " is missing or empty - "
            "run packaging/runtime_seed.py before PyInstaller."
        )
if os.path.isdir(_seed):
    datas.append((_seed, "runtime_seed"))

# THE ANCHORED TRUST ROOT: ship the CA bundle as DATA we control, so a frozen
# body always has a verifiable trust store regardless of the builder's OpenSSL
# paths. harness/tls_trust.py points SSL_CERT_FILE at it when the ambient store
# is empty. Deterministic placement — never left to a PyInstaller auto-hook.
try:
    import certifi as _certifi_mod
    _ca = _certifi_mod.where()
    if os.path.isfile(_ca):
        datas.append((_ca, "certifi"))
except Exception:
    pass

# mempalace + chromadb pull a lot in dynamically; collect generously.
hiddenimports = [
    "identity_sync",   # frozen body_launch imports it top-level (no parent pkg)
    "body_launch",     # shell.py lazy-imports it; not visible to PyInstaller static scan
    "fetch_model",     # body_launch imports it top-level in frozen context
    # harness submodules listed explicitly — collect_submodules() only works for
    # installed packages; harness is a local directory so it returns zero results.
    # Any import inside a function body is also invisible to static analysis.
    "harness.agent", "harness.ambient", "harness.boot", "harness.boot_healing",
    "harness.cascade", "harness.compaction", "harness.compass",
    "harness.compass_navigator", "harness.compass_profile", "harness.constitution",
    "harness.crier", "harness.error_humanizer", "harness.fresh_narrative",
    "harness.graft", "harness.job_watcher", "harness.journal", "harness.keyring",
    "harness.local_approval", "harness.look", "harness.melious_discovery",
    "harness.memory", "harness.mind_sync", "harness.palace", "harness.palace_diary",
    "harness.principles", "harness.prompt_trace", "harness.providers",
    "harness.safety", "harness.scars",
    "harness.scheduler", "harness.stdio_guard", "harness.testimony", "harness.tls_trust", "harness.tools",
    "harness.toolshed", "harness.ui_approval", "harness.update_check",
    "harness.kin_drop", "harness.kinlink", "harness.kin_watch",
]
for pkg in ("mempalace", "chromadb", "anthropic", "flask", "dotenv",
            "google.generativeai", "discord", "tzdata", "webview",
            # pywebview's Windows backend (EdgeChromium/WebView2) loads `clr`
            # from pythonnet dynamically; PyInstaller can't see that, so name
            # the modules explicitly or webview.start() dies at runtime.
            "webview.platforms", "clr_loader", "pythonnet",
            # System-tray presence (pystray) + its image dep (Pillow). The tray
            # gives the body a visible presence in browser-mode and lets the
            # harness own the main thread (the fix for the silent-exit death).
            "pystray", "PIL",
            # WinRT projection for the MSIX StartupTask heal (v0.21.1). The
            # winrt-* wheels are namespace packages of compiled .pyd modules
            # loaded dynamically; without collection the heal dies at import
            # and every pre-v0.17.0 upgrade stays dark at logon.
            "winrt",
            # The kin dead drop (harness/kin_drop.py) imports
            # cryptography.hazmat.primitives.hpke inside a function; the Mind is
            # loaded from outside the bundle, so nothing frozen imports it and
            # PyInstaller leaves it out. Collect the whole package (2026-10-12:
            # the Linux AppImage could read the witness but not seal a letter).
            "cryptography"):
    try:
        hiddenimports += collect_submodules(pkg)
    except Exception:
        pass
# `clr` is a compiled extension surfaced by pythonnet; ensure it is named.
for mod in ("clr", "clr_loader.ffi"):
    if mod not in hiddenimports:
        hiddenimports.append(mod)
for pkg in ("chromadb", "mempalace"):
    try:
        datas += collect_data_files(pkg)
    except Exception:
        pass
# tzdata ships the IANA zoneinfo database as package data — required on Windows,
# which has no system tz db, so ZoneInfo("Europe/Stockholm") can resolve.
try:
    datas += collect_data_files("tzdata")
except Exception:
    pass

a = Analysis(
    [os.path.join(ROOT, "packaging", "common", "shell.py")],
    pathex=[ROOT, os.path.join(ROOT, "packaging", "common")],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="aedelgard-body",
    # No console window on Windows (a black terminal flash is unprofessional
    # for a double-clicked app); keep it elsewhere where users may launch
    # from a shell. Logs still go to the body's data dir regardless.
    console=(sys.platform != "win32"),
    disable_windowed_traceback=False,
    icon=(os.path.join(ROOT, "packaging", "windows", "aedelgard.ico")
          if sys.platform == "win32" else None),
)
# ── Logon launcher (Windows only) ────────────────────────────────────────────
# A tiny second exe that the MSIX StartupTask points at. It re-execs the real
# body exe with --logon (MSIX startup tasks cannot pass arguments themselves).
# Shares this Analysis's PYZ + binaries via the shared COLLECT, so it adds only
# a small bootstrap exe to the onedir, not a second copy of the payload.
logon_scripts = Analysis(
    [os.path.join(ROOT, "packaging", "common", "body_logon.py")],
    pathex=[ROOT],
    binaries=[],
    datas=[],
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter"],
    noarchive=False,
) if sys.platform == "win32" else None

if logon_scripts is not None:
    logon_pyz = PYZ(logon_scripts.pure)
    logon_exe = EXE(
        logon_pyz, logon_scripts.scripts, [],
        exclude_binaries=True,
        name="aedelgard-body-logon",
        console=False,  # silent at logon
        disable_windowed_traceback=False,
        icon=os.path.join(ROOT, "packaging", "windows", "aedelgard.ico"),
    )
    coll = COLLECT(
        exe, logon_exe,
        a.binaries, a.datas,
        strip=False, upx=False,
        name="aedelgard-body",
    )
else:
    coll = COLLECT(
        exe, a.binaries, a.datas,
        strip=False, upx=False,
        name="aedelgard-body",
    )
