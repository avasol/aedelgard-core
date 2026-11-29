# macOS packaging — the first-class build

Builds a **signed, notarized, stapled** `.dmg` for the Aedelgard body on real Apple
hardware. Two artifacts, one per architecture:

| Artifact | Runner | Arch |
|---|---|---|
| `Aedelgard-Body-<ver>-arm64.dmg` | `macos-14` | Apple Silicon (primary) |
| `Aedelgard-Body-<ver>-x86_64.dmg` | `macos-13` | Intel (secondary) |

No `universal2` — the dependency chain (onnxruntime, via ChromaDB) ships arch-specific
wheels only, so a single universal binary would require compiling ONNX from source.

## Why macOS is not a Windows job

Windows signs with **Authenticode** (SSL.com eSigner, EV). macOS signs with **Apple's own
CA** (`Developer ID Application`) and *additionally* requires **notarization** — Gatekeeper
refuses an unsigned or un-notarized app with a wall. eSigner never covered Apple. The
trust chain, the credential, and the tooling are all different.

## Files

| File | Role |
|---|---|
| `aedelgard_body_mac.spec` | PyInstaller spec — **execs the shared spec** and adds the `.app` `BUNDLE`. One source of truth for what ships. |
| `entitlements.plist` | Hardened-runtime entitlements (unsigned-memory, library-validation, dyld) — required so the frozen body's third-party dylibs load under notarization. |
| `build_app.sh` | The driver: freeze → codesign → notarize → staple → dmg → sign/notarize/staple dmg → `spctl` proof → hash → upload. |

The `.icns` is **not** committed — `build_app.sh` generates it from the keystone PNG
(`packaging/common/icon_render/aedelgard_512.png`) at build time, so there is no binary
icon to drift from the source art.

## The sequence (build_app.sh)

1. `iconutil` builds `aedelgard.icns` from the keystone.
2. `pyinstaller packaging/mac/aedelgard_body_mac.spec` → `dist/Aedelgard Body.app`.
3. **BOOT SMOKE TEST** — run the frozen binary headless; `/healthz` must answer
   `{"service": "aedelgard-body"}`. A signature can be perfect while the app dies
   at import; this catches a notarized corpse (the Linux driver's discipline).
4. `codesign --deep --options runtime --entitlements …` the app.
5. Zip → `notarytool submit --wait` → `stapler staple` the **app**.
6. `hdiutil create` the `.dmg` **from the stapled app**.
7. `codesign` → `notarytool submit --wait` → `stapler staple` the **dmg**.
8. `spctl -a -vvv -t install` must say **accepted** — proof, not promise. The build
   *fails* rather than publish an artifact Gatekeeper refuses.
9. SHA-256 → upload to the GitHub Release for the tag.

## macOS shell parity

The **Mind** is identical to Windows/Linux (one platform-agnostic zip). The macOS
**shell** matches the Windows shell feature-for-feature:

| Feature | How (macOS idiom) |
|---|---|
| Native app window | pywebview → WebKit backend (`pyobjc`) — a real window, no browser chrome |
| Menu-bar presence | pystray + Pillow (`pyobjc`) |
| Auto-start at login | `~/Library/LaunchAgents/com.millenion.aedelgard.body.plist`, loaded via `launchctl bootstrap gui/$(id -u)` — arms once, respects user removal |
| Boot smoke test | `/healthz` check in `build_app.sh` |

The window deps are installed in the **workflow's mac-only step**, never in
`requirements.txt` — editing `requirements.txt` classifies as a Shell change and
fires the Windows eSigner route (~\$900). Keeping them mac-local keeps Windows free.

## Running it

Locally (dry, no Apple round-trip):

```bash
BODY_VERSION=0.26.0 TAG=v0.26.0 SKIP_NOTARIZE=1 bash packaging/mac/build_app.sh
```

Via CI (the real path) — dispatched by `release.py` **Route C**, not by a tag push:

```bash
gh workflow run macos-release.yml -f tag=v0.26.0
```

## Secrets (GitHub repo → Settings → Secrets and variables → Actions)

| Secret | Contents |
|---|---|
| `APPLE_CERT_P12_BASE64` | base64 of `devid_app_ci.p12` (Developer ID Application) |
| `APPLE_CERT_PASSWORD` | that p12's export password |
| `ASC_KEY_ID` | App Store Connect API key id |
| `ASC_ISSUER_ID` | App Store Connect issuer id |
| `ASC_KEY_P8_BASE64` | base64 of `AuthKey_XXXX.p8` (notarization key) |

`GITHUB_TOKEN` (automatic, `contents:write`) uploads the assets.

⚠️ **Secrets never enter the repo** — same discipline as `keyring.enc`. They live only in
GitHub encrypted secrets, the keychain, and the private share.

## Release-gate discipline

Do **not** ship the macOS card on `/download` until a stapled build passes
`spctl -a -vvv -t install` **and launches on real hardware**. An artifact Gatekeeper
throws a wall at is worse than no download at all.
