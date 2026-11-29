# -*- mode: python ; coding: utf-8 -*-
"""macOS Shell spec — reuses the SHARED body spec verbatim, then adds the .app
BUNDLE step that macOS requires.

The shared spec (packaging/common/aedelgard_body.spec) produces a plain onedir
`coll`. macOS needs more than that to be double-clickable: a BUNDLE wrapping the
onedir into `Aedelgard Body.app`, carrying an Info.plist (bundle id, version,
high-res flag) and an .icns icon.

Why we EXEC the shared spec instead of copying it
-------------------------------------------------
The datas + hiddenimports lists in the shared spec are the SINGLE source of
truth for what ships inside every body, on every platform. A second, copied
list would silently drift the instant someone adds a harness module on the
Windows side — and the mac body would then boot missing an organ, invisibly.
Exec-ing the shared spec keeps ONE list, one truth, for all platforms.

Why this file lives under packaging/mac/ (and the shared spec is untouched)
--------------------------------------------------------------------------
release.py classifies any change under packaging/common/** as a Shell change and
fires the Windows eSigner route (a ~$900 EV signature). Adding a macOS-gated
BUNDLE to the shared spec would therefore buy a needless Windows signature on
the next Windows release. Keeping the macOS shell logic here — under
packaging/mac/**, which classifies as Route C — leaves the Windows path
completely untouched. Surgical: the mac change touches only mac files.

Build (from repo root):  pyinstaller packaging/mac/aedelgard_body_mac.spec --noconfirm
Output:                  dist/Aedelgard Body.app     (then signed by build_dmg.sh)
"""
import os
import sys

ROOT = os.path.abspath(os.getcwd())
_common = os.path.join(ROOT, "packaging", "common", "aedelgard_body.spec")
if not os.path.isfile(_common):
    raise SystemExit("cannot find the shared body spec at " + _common)

# Run the shared spec in this namespace. PyInstaller injects Analysis/PYZ/EXE/
# COLLECT/BUNDLE into every spec's globals; carry them across so the exec'd spec
# finds them, then take its COLLECT result (`coll`).
_g = dict(globals())
_g["__file__"] = _common
exec(compile(open(_common, encoding="utf-8").read(), _common, "exec"), _g)
coll = _g["coll"]

_ver = os.environ.get("BODY_VERSION", "0.0.0").strip()
_icns = os.path.join(ROOT, "packaging", "mac", "aedelgard.icns")
if not os.path.isfile(_icns):
    raise SystemExit(
        "missing icon " + _icns + " — build it first "
        "(packaging/mac/build_app.sh generates it from the keystone PNG)"
    )

app = BUNDLE(
    coll,
    name="Aedelgard Body.app",
    icon=_icns,
    bundle_identifier="com.millenion.aedelgard.body",
    info_plist={
        "CFBundleName": "Aedelgard Body",
        "CFBundleDisplayName": "Aedelgard Body",
        "CFBundleShortVersionString": _ver,
        "CFBundleVersion": _ver,
        "CFBundlePackageType": "APPL",
        "LSMinimumSystemVersion": "12.0",
        "NSHighResolutionCapable": True,
        # A normal, visible app (shows in the Dock). Not an agent/service app.
        "LSUIElement": False,
    },
)
