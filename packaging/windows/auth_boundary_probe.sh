#!/usr/bin/env bash
# eSigner auth-boundary probe — LINUX control (signs nothing).
# Companion to auth_boundary_probe.ps1. Runs the SAME no-TOTP auth tiers on a
# Linux CI runner so we can compare Linux-CI vs Windows-CI with IDENTICAL
# secrets. If Linux passes and Windows fails, the GitHub Windows runner /
# its egress IP is the culprit (matches SSLcom/ci-images#5), NOT our creds.
#
# NOTE: CodeSignTool reads ./conf/code_sign_tool.properties RELATIVE to its CWD,
# so we MUST cd into the extracted bundle and invoke via its own launcher — the
# same way it works on a local box. Invoking the jar from elsewhere throws
# FileNotFoundException before any auth happens.
set -uo pipefail
echo "==================== eSigner AUTH-BOUNDARY PROBE (LINUX) ===================="
python3 - <<PY
import hashlib, os
s = os.environ.get("ES_TOTP_SECRET","")
print("TOTP secret length in CI:", len(s))
print("TOTP secret SHA-256 (CI):", hashlib.sha256(s.encode()).hexdigest())
print("Password length in CI:", len(os.environ.get("ES_PASSWORD","")))
PY

CST_VER="1.3.2"
CST_URL="https://github.com/SSLcom/CodeSignTool/releases/download/v${CST_VER}/CodeSignTool-v${CST_VER}.zip"
TMP="$(mktemp -d)"
echo "Downloading CodeSignTool v${CST_VER} (generic bundle)..."
curl -sL -o "$TMP/cst.zip" "$CST_URL"
unzip -o -q "$TMP/cst.zip" -d "$TMP/cst"

# Find the dir that actually contains conf/code_sign_tool.properties
BUNDLE="$(dirname "$(find "$TMP/cst" -path '*/conf/code_sign_tool.properties' -not -path '*__MACOSX*' | head -1)")"
BUNDLE="$(dirname "$BUNDLE")"   # parent of conf/
echo "bundle dir: $BUNDLE"
cd "$BUNDLE" || { echo "cannot cd into bundle"; exit 0; }
chmod +x ./CodeSignTool.sh 2>/dev/null || true
ls -1 . | head

echo ""
echo "--- TIER 1: get_credential_ids (username + password ONLY, no TOTP) ---"
OUT1="$(./CodeSignTool.sh get_credential_ids -username="$ES_USERNAME" -password="$ES_PASSWORD" 2>&1)"
echo "$OUT1"

echo ""
echo "--- TIER 2: credential_info (credential_id + username + password, no TOTP) ---"
OUT2="$(./CodeSignTool.sh credential_info -username="$ES_USERNAME" -password="$ES_PASSWORD" -credential_id="$ES_CREDENTIAL_ID" 2>&1)"
echo "$OUT2"

echo ""
echo "==================== PROBE VERDICT (LINUX) ===================="
if echo "$OUT1" | grep -qi "authorization grant"; then
  echo "VERDICT: LINUX-CI TIER 1 FAILED (grant error) -> even Linux CI cannot auth with these creds. Not a Windows-only issue; suspect the account/endpoint or CI egress broadly (need SSL.com support or an allowlisted runner)."
elif echo "$OUT1" | grep -qiE "Credential ID|e0e0dc40"; then
  echo "VERDICT: LINUX-CI TIER 1 PASSED (got a credential id) -> Linux CI authenticates fine with the SAME secrets that fail on Windows CI. The Windows runner (or its egress IP) is the culprit. FIX: sign on a Linux CI runner."
else
  echo "VERDICT: inconclusive — inspect TIER 1 output above."
fi
echo "=============================================================="
exit 0
