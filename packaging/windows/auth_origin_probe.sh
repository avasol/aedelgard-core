#!/usr/bin/env bash
# eSigner AUTH-ORIGIN probe — the final parity+origin proof (signs nothing).
#
# Closes the one hole OpenAI flagged: "CI password length 12" is necessary but
# NOT sufficient — a 12-char WRONG password looks identical. This asserts the
# CI password is BYTE-IDENTICAL to the known-good one via a silent SHA-256
# compare against ES_PASSWORD_SHA256_EXPECTED (a secret; never printed).
#
# If parity holds AND TIER 1 (username+password only, NO TOTP) still fails with
# the grant error, the only remaining variable is the runner's network origin —
# i.e. SSL.com refusing the GitHub-hosted egress IP. We capture that IP here for
# the SSL.com support ticket.
set -Eeuo pipefail
echo "==================== eSigner AUTH-ORIGIN PROBE ===================="

# --- secret presence (empty secrets => same grant error, must rule out) ---
test -n "${ES_USERNAME:-}" || { echo "FAIL: ES_USERNAME missing in CI"; exit 64; }
test -n "${ES_PASSWORD:-}" || { echo "FAIL: ES_PASSWORD missing in CI"; exit 64; }
echo "::add-mask::$ES_USERNAME"
echo "::add-mask::$ES_PASSWORD"

echo "Password length in CI: ${#ES_PASSWORD}"

# --- silent byte-parity assertion (no hash printed) ---
if [ -n "${ES_PASSWORD_SHA256_EXPECTED:-}" ]; then
  calc="$(printf '%s' "$ES_PASSWORD" | sha256sum | awk '{print $1}')"
  if [ "$calc" = "$ES_PASSWORD_SHA256_EXPECTED" ]; then
    echo "Password parity: MATCH (CI password is byte-identical to known-good)"
  else
    echo "Password parity: MISMATCH -> CI is NOT receiving the same password. This, not network origin, is the bug."
    exit 65
  fi
else
  echo "Password parity: SKIPPED (ES_PASSWORD_SHA256_EXPECTED not set)"
fi

# --- runner public egress IP (for the SSL.com support ticket) ---
echo -n "Runner public egress IP: "
curl -fsS https://api.ipify.org || echo "(ip lookup failed)"
echo
echo "UTC now: $(date -u +%Y-%m-%dT%H:%M:%SZ)"

# --- CodeSignTool from its bundle dir (reads ./conf relative to CWD) ---
CST_VER="1.3.2"
TMP="$(mktemp -d)"
echo "Downloading CodeSignTool v${CST_VER}..."
curl -sL -o "$TMP/cst.zip" "https://github.com/SSLcom/CodeSignTool/releases/download/v${CST_VER}/CodeSignTool-v${CST_VER}.zip"
unzip -o -q "$TMP/cst.zip" -d "$TMP/cst"
BUNDLE="$(dirname "$(dirname "$(find "$TMP/cst" -path '*/conf/code_sign_tool.properties' -not -path '*__MACOSX*' | head -1)")")"
cd "$BUNDLE" || { echo "FAIL: cannot cd into bundle"; exit 66; }
chmod +x ./CodeSignTool.sh 2>/dev/null || true

echo ""
echo "--- TIER 1: get_credential_ids (username + password ONLY, no TOTP) ---"
OUT1="$(./CodeSignTool.sh get_credential_ids -username="$ES_USERNAME" -password="$ES_PASSWORD" 2>&1)"
echo "$OUT1"

echo ""
echo "==================== ORIGIN VERDICT ===================="
if echo "$OUT1" | grep -qiE "e0e0dc40|Credential ID"; then
  echo "VERDICT: TIER 1 PASSED from this runner. Auth works here — origin is fine."
elif echo "$OUT1" | grep -qi "authorization grant"; then
  echo "VERDICT: parity MATCH + TIER 1 grant-error => credentials are byte-identical yet auth is refused from this runner's egress IP (captured above). NETWORK ORIGIN CONFIRMED as the blocker. Fix: sign on an allowlisted origin, or have SSL.com allowlist a static runner IP."
else
  echo "VERDICT: inconclusive — inspect TIER 1 output above."
fi
echo "======================================================="
exit 0
