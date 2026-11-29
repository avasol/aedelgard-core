#!/usr/bin/env bash
# Aedelgard body — macOS BUILD DRIVER (sign + notarize + package a .dmg)
#
# Runs ON a macOS runner (GitHub Actions macos-15 = arm64, macos-15-intel = x86_64).
# Mirrors the discipline of packaging/linux/ec2_build_appimage.sh: build,
# verify by SUBSTANCE, upload to the GitHub Release, hash, success marker.
#
# The one thing macOS adds that no other platform needs: NOTARIZATION. An
# unsigned or un-notarized .app is opened by Gatekeeper with a wall — worse
# than offering no download at all. So the sequence is strict:
#
#   1. PyInstaller -> dist/Aedelgard Body.app      (the frozen onedir, in a BUNDLE)
#   2. codesign the .app with hardened runtime + entitlements
#   3. notarize the .app, then STAPLE the ticket into it
#   4. build the .dmg FROM the stapled .app
#   5. sign + notarize + staple the .dmg itself
#   6. prove it: `spctl -a -t install` must say "accepted"
#
# Environment contract (set by the workflow):
#   BODY_VERSION      e.g. 0.26.0            (required)
#   TAG               e.g. v0.26.0           (required, for the Release upload)
#   ARCH              arm64 | x86_64         (default: derived from uname)
#   SIGN_IDENTITY     "Developer ID Application: Millenion AB (8XJ5R2CB3G)"
#   ASC_KEY_P8_PATH   path to AuthKey_XXXX.p8 (notarization key)
#   ASC_KEY_ID        App Store Connect key id
#   ASC_ISSUER_ID     App Store Connect issuer id
#   GH_TOKEN          PAT with repo scope, for the Release upload
#   GITHUB_REPOSITORY avasol/aedelgard-body
#   SKIP_NOTARIZE=1   local dry build only (no Apple round-trip)
#
# Success marker: the literal line `BUILD_OK <tag> @ <sha256>`.
set -euo pipefail

TAG="${TAG:?TAG required (release tag, e.g. v0.26.0)}"
BODY_VERSION="${BODY_VERSION:?BODY_VERSION required (e.g. 0.26.0)}"
ARCH="${ARCH:-$(uname -m)}"
case "$ARCH" in
  arm64|aarch64) ARCH="arm64" ;;
  x86_64|amd64)  ARCH="x86_64" ;;
esac
SIGN_IDENTITY="${SIGN_IDENTITY:-Developer ID Application: Millenion AB (8XJ5R2CB3G)}"
REPO="${GITHUB_REPOSITORY:-avasol/aedelgard-body}"
VOLNAME="Aedelgard Body"
DMG="dist/Aedelgard-Body-${ARCH}.dmg"
ZIP="dist/Aedelgard-Body-${ARCH}.zip"
APP="dist/Aedelgard Body.app"
SKIP_NOTARIZE="${SKIP_NOTARIZE:-0}"

log() { echo "[$(date -u +%H:%M:%S)] $*"; }

# notarize_or_die <file>: submit, and on any status but Accepted print Apple's
# own log (the issue list) and stop — never staple a rejected ticket blind
# (v0.28.0, 2026-10-15: Invalid went unexplained into five staple retries).
notarize_or_die() {
  local f="$1" out id status rc=0
  # The `|| rc=$?` is load-bearing under `set -euo pipefail`: without it the
  # shell dies ON THE ASSIGNMENT LINE when notarytool exits non-zero (403
  # "agreement missing", network failure), so Apple's diagnostic is captured
  # into $out and never printed — a silent, unexplained release failure.
  out="$(xcrun notarytool submit "$f" \
    --key "$ASC_KEY_P8_PATH" --key-id "$ASC_KEY_ID" --issuer "$ASC_ISSUER_ID" \
    --wait 2>&1)" || rc=$?
  echo "$out"
  # No `exit` inside awk: it would SIGPIPE the writer and, under pipefail,
  # turn a successful submit into a failed pipeline.
  id="$(echo "$out" | awk '/^  id: / && !found {print $2; found=1}')"
  status="$(echo "$out" | awk '/^  status: /{s=$2} END{print s}')"
  if [ "$rc" -ne 0 ] || [ "$status" != "Accepted" ]; then
    echo "NOTARIZE_${status:-UNKNOWN} — Apple's log for ${id:-<none>}:"
    if [ -n "$id" ]; then
      xcrun notarytool log "$id" --key "$ASC_KEY_P8_PATH" --key-id "$ASC_KEY_ID" --issuer "$ASC_ISSUER_ID" 2>&1 || true
    fi
    exit 1
  fi
}

staple_with_retry() {
  local attempt
  for attempt in 1 2 3 4 5; do
    if xcrun stapler staple "$1"; then
      return 0
    fi
    if [ "$attempt" -lt 5 ]; then
      log "stapler staple failed (attempt $attempt/5); retrying in ${STAPLE_RETRY_SLEEP:-30}s"
      sleep "${STAPLE_RETRY_SLEEP:-30}"
    fi
  done
  return 1
}

validate_with_retry() {
  local attempt
  for attempt in 1 2 3 4 5; do
    if xcrun stapler validate "$1"; then
      return 0
    fi
    if [ "$attempt" -lt 5 ]; then
      log "stapler validate failed (attempt $attempt/5); retrying in ${STAPLE_RETRY_SLEEP:-30}s"
      sleep "${STAPLE_RETRY_SLEEP:-30}"
    fi
  done
  return 1
}

if [ "$(uname -s)" != "Darwin" ]; then
  echo "REFUSE: this driver runs on macOS only (used uname -s=$(uname -s))"; exit 1
fi

# ── 0. icon: generate the .icns from the keystone PNG ────────────────────────
log "generating aedelgard.icns from the keystone"
SRC_PNG="packaging/common/icon_render/aedelgard_512.png"
[ -f "$SRC_PNG" ] || { echo "MISSING_ICON_SOURCE $SRC_PNG"; exit 1; }
ICONSET="$(mktemp -d)/aedelgard.iconset"
mkdir -p "$ICONSET" packaging/mac
for SZ in 16 32 128 256 512; do
  sips -z "$SZ" "$SZ" "$SRC_PNG" --out "$ICONSET/icon_${SZ}x${SZ}.png" >/dev/null
  sips -z $((SZ*2)) $((SZ*2)) "$SRC_PNG" --out "$ICONSET/icon_${SZ}x${SZ}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o packaging/mac/aedelgard.icns
log "icon ready: packaging/mac/aedelgard.icns"

# ── 0.5 stage the runtime seed ───────────────────────────────────────────────
# THE SEED IN THE PACKAGE (SPEC_runtime_seed.md §4): stage this platform's pinned
# CPython archive + the drone-tool wheels as DATA, then demand the shared spec
# carries them (AEDELGARD_REQUIRE_SEED=1 refuses a Shell built without its seed).
export AEDELGARD_REQUIRE_SEED=1
log "staging the runtime seed"
# Apple's notary unpacks a nested .tar.gz, so the macOS seed ships sealed (SPEC_runtime_seed.md §7).
python3 packaging/runtime_seed.py --sealed --out build/runtime_seed

# ── 1. freeze ────────────────────────────────────────────────────────────────
log "pyinstaller: building $APP (BODY_VERSION=$BODY_VERSION, arch=$ARCH)"
BODY_VERSION="$BODY_VERSION" pyinstaller packaging/mac/aedelgard_body_mac.spec --noconfirm --clean
[ -d "$APP" ] || { echo "APP_MISSING $APP"; exit 1; }

# ── 1.5 BOOT SMOKE TEST (substance, not signature) ───────────────────────────
# Boot the frozen binary headless and require /healthz to identify the body.
# A signature can be perfect while the app dies at import (a missing hiddenimport
# or a bad path) — a notarized corpse is worse than a build that fails loudly.
# The Linux driver boots its artifact for exactly this reason; macOS now does too.
# BROWSER=true makes webbrowser.open() a no-op (Python honours $BROWSER), so no
# window/browser is attempted in CI.
log "smoke test: booting the frozen binary"
SMOKE_HOME="$(mktemp -d)"
SMOKE_PORT=8090
HOME="$SMOKE_HOME" TOWER_PORT=$SMOKE_PORT BROWSER=true \
  "$APP/Contents/MacOS/aedelgard-body" >"$SMOKE_HOME/smoke.log" 2>&1 &
SMOKE_PID=$!
SMOKE_OK=0
for _ in $(seq 1 40); do
  sleep 3
  if curl -fsS --max-time 2 "http://127.0.0.1:$SMOKE_PORT/healthz" 2>/dev/null | grep -q '"aedelgard-body"'; then
    SMOKE_OK=1; break
  fi
  kill -0 "$SMOKE_PID" 2>/dev/null || break   # process died — stop waiting
done
kill "$SMOKE_PID" 2>/dev/null || true
pkill -f aedelgard-body 2>/dev/null || true
if [ "$SMOKE_OK" != "1" ]; then
  echo "SMOKE_FAIL — last 40 lines of smoke.log:"
  tail -40 "$SMOKE_HOME/smoke.log" 2>/dev/null || true
  exit 1
fi
log "smoke test passed: /healthz identified aedelgard-body"

# ── 2. base verification cadence; sign the whole bundle ─────────────────────────
# Extra-certs: notarization wants the Developer ID G2 intermediate present so
# Apple can build the full chain from the leaf we sign with.
log "signing the app (hardened runtime + entitlements)"
codesign --force --deep --options runtime --timestamp \
  --entitlements packaging/mac/entitlements.plist \
  --sign "$SIGN_IDENTITY" "$APP"
log "verifying the signature"
codesign --verify --deep --strict --verbose=2 "$APP"
log "signature details:"
codesign -dvvv "$APP" 2>&1 | sed 's/^/    /'

# ── 3. notarize the .app, then staple the ticket INTO it ─────────────────────
# We notarize the .app first (as a zip) and staple, so that the app INSIDE the
# dmg is already trusted; the dmg is then a second, independent notarization.
if [ "$SKIP_NOTARIZE" = "1" ]; then
  log "SKIP_NOTARIZE=1 — skipping Apple round-trip (local dry build)"
else
  : "${ASC_KEY_P8_PATH:?ASC_KEY_P8_PATH required for notarization}"
  : "${ASC_KEY_ID:?ASC_KEY_ID required for notarization}"
  : "${ASC_ISSUER_ID:?ASC_ISSUER_ID required for notarization}"

  log "zipping the app for notarization"
  ditto -c -k --keepParent "$APP" "$ZIP"
  log "submitting the app to notarytool (waiting)"
  notarize_or_die "$ZIP"
  log "stapling the app"
  staple_with_retry "$APP"
  validate_with_retry "$APP"
fi

# ── 4. build the .dmg from the STAPLED app ───────────────────────────────────
# The volume carries FOUR things, so INSTALL and EXIT are both obvious — the
# gap that left a user unable to uninstall or replace a body trapped by its own
# running process + LaunchAgent (2026-09-30, the iMac):
#   Aedelgard Body.app          the app
#   Applications -> /Applications  the drag-target (macOS install idiom)
#   Uninstall Aedelgard Body.command  stops the body, disarms autostart, removes the app
#   READ ME.txt                 install / update / uninstall / where-your-mind-lives
log "building the dmg"
rm -f "$DMG"
STAGE="$(mktemp -d)"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
cp "packaging/mac/Uninstall Aedelgard Body.command" "$STAGE/"
cp "packaging/mac/READ ME.txt" "$STAGE/"
chmod +x "$STAGE/Uninstall Aedelgard Body.command"
xattr -cr "$STAGE/Uninstall Aedelgard Body.command" 2>/dev/null || true
hdiutil create -volname "$VOLNAME" -srcfolder "$STAGE" -ov -format UDZO "$DMG"
rm -rf "$STAGE"
[ -f "$DMG" ] || { echo "DMG_MISSING $DMG"; exit 1; }

# ── 5. sign + notarize + staple the dmg itself ───────────────────────────────
log "signing the dmg"
codesign --force --timestamp --sign "$SIGN_IDENTITY" "$DMG"
if [ "$SKIP_NOTARIZE" != "1" ]; then
  log "submitting the dmg to notarytool (waiting)"
  notarize_or_die "$DMG"
  log "stapling the dmg"
  staple_with_retry "$DMG"
  validate_with_retry "$DMG"
fi

# ── 6. proof, not promise: Gatekeeper's own verdict ──────────────────────────
log "spctl assessment (must say accepted)"
if ! spctl -a -vvv -t install "$DMG" 2>&1 | tee /tmp/spctl.out | sed 's/^/    /'; then
  echo "GATEKEEPER_REJECTED — refusing to publish an artifact Gatekeeper refuses"
  cat /tmp/spctl.out
  exit 1
fi
grep -q "accepted" /tmp/spctl.out || {
  echo "GATEKEEPER_NOT_ACCEPTED — spctl did not report 'accepted'"; exit 1; }

# ── 7. hash ──────────────────────────────────────────────────────────────────
SHA256="$(shasum -a 256 "$DMG" | awk '{print $1}')"
log "sha256: $SHA256"
echo "$SHA256  $(basename "$DMG")" > "dist/$(basename "$DMG" .dmg).sha256"

# ── 8. upload to the GitHub Release (idempotent) ─────────────────────────────
if [ -n "${GH_TOKEN:-}" ]; then
  log "resolving release for tag $TAG"
  REL_ID="$(curl -fsS -H "Authorization: token $GH_TOKEN" \
    "https://api.github.com/repos/${REPO}/releases/tags/${TAG}" | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')"
  for ASSET in "$DMG" "dist/$(basename "$DMG" .dmg).sha256"; do
    NAME="$(basename "$ASSET")"
    OLD="$(curl -fsS -H "Authorization: token $GH_TOKEN" \
      "https://api.github.com/repos/${REPO}/releases/${REL_ID}/assets" \
      | python3 -c "import sys,json;print(next((a['id'] for a in json.load(sys.stdin) if a['name']=='${NAME}'),''))")"
    [ -n "$OLD" ] && curl -fsS -X DELETE -H "Authorization: token $GH_TOKEN" \
      "https://api.github.com/repos/${REPO}/releases/assets/${OLD}" >/dev/null
    log "uploading $NAME"
    curl -fsS -X POST -H "Authorization: token $GH_TOKEN" \
      -H "Content-Type: application/octet-stream" --data-binary @"$ASSET" \
      "https://uploads.github.com/repos/${REPO}/releases/${REL_ID}/assets?name=${NAME}" >/dev/null
  done
else
  log "GH_TOKEN unset — skipping release upload (artifact left in dist/)"
fi

echo "BUILD_OK ${TAG} @ ${SHA256}"
