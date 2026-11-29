# eSigner auth-boundary probe (diagnostic only — signs nothing real).
# Purpose: isolate WHERE the "authorization grant is invalid" failure lives on
# the Windows runner, using SSL.com's own command tiers (per the CodeSignTool
# command guide):
#   get_credential_ids  -> needs ONLY username + password (NO TOTP)
#   credential_info     -> needs credential_id + username + password (NO TOTP)
#   sign                -> needs the TOTP secret (this is where OTP is computed)
# Truth table (wizards' brief, 2026-07-04):
#   get_credential_ids fails             -> NOT a TOTP problem: user/pass/endpoint/runtime.
#   creds pass, credential_info fails    -> credential_id/user/cert pairing problem.
#   both pass, sign fails                -> now (and only now) suspect TOTP/clock/cert state.
# Invoked directly via `java -jar` (no CodeSignTool.bat) so nothing is mangled.
$ErrorActionPreference = 'Stop'

Write-Host "==================== eSigner AUTH-BOUNDARY PROBE ===================="

# --- Non-secret fingerprint of the TOTP secret (proves CI sees the right bytes
#     WITHOUT leaking it): length + SHA-256, compared to expected if provided. ---
function Sha256Utf8([string]$s) {
  $b = [Text.Encoding]::UTF8.GetBytes($s)
  $sha = [Security.Cryptography.SHA256]::Create()
  try { $h = $sha.ComputeHash($b) } finally { $sha.Dispose() }
  return (($h | ForEach-Object { $_.ToString("x2") }) -join "")
}
$totp = $env:ES_TOTP_SECRET
Write-Host ("TOTP secret length in CI: " + $totp.Length)
Write-Host ("TOTP secret SHA-256 (CI): " + (Sha256Utf8 $totp))
Write-Host ("Username in CI: " + $env:ES_USERNAME)
Write-Host ("Password length in CI: " + $env:ES_PASSWORD.Length)
Write-Host ("Credential ID in CI: " + $env:ES_CREDENTIAL_ID)

# --- Download CodeSignTool (same pinned version the build uses) --------------
$cstVer = "1.3.2"
$cstUrl = "https://github.com/SSLcom/CodeSignTool/releases/download/v$cstVer/CodeSignTool-v$cstVer-windows.zip"
$cstZip = "$env:RUNNER_TEMP\CodeSignTool_probe.zip"
$cstDir = "$env:RUNNER_TEMP\CodeSignTool_probe"
Write-Host "Downloading CodeSignTool v$cstVer for the probe..."
Invoke-WebRequest -Uri $cstUrl -OutFile $cstZip
Expand-Archive -Path $cstZip -DestinationPath $cstDir -Force

$java = (Get-ChildItem -Path $cstDir -Recurse -Filter "java.exe" |
         Where-Object { $_.FullName -notmatch "__MACOSX" } | Select-Object -First 1).FullName
$jar  = (Get-ChildItem -Path $cstDir -Recurse -Filter "code_sign_tool-*.jar" |
         Where-Object { $_.FullName -notmatch "__MACOSX" } | Select-Object -First 1).FullName
if (-not $java) { throw "probe: bundled java.exe not found." }
if (-not $jar)  { throw "probe: code_sign_tool jar not found." }
Write-Host "probe java: $java"
Write-Host "probe jar:  $jar"

$cstRoot = Split-Path $java -Parent | Split-Path -Parent  # ...\ up from bin\ to jdk, then root varies
$cstRoot = Split-Path $jar -Parent | Split-Path -Parent   # root that holds jar\ dir
Push-Location (Split-Path $jar -Parent | Split-Path -Parent)

$authArgs = @("-username=$env:ES_USERNAME", "-password=$env:ES_PASSWORD")

Write-Host "`n--- TIER 1: get_credential_ids (username + password ONLY, no TOTP) ---"
& $java "-jar" $jar "get_credential_ids" @authArgs
$t1 = $LASTEXITCODE
Write-Host ("TIER 1 exit: " + $t1)

Write-Host "`n--- TIER 2: credential_info (credential_id + username + password, no TOTP) ---"
& $java "-jar" $jar "credential_info" @authArgs "-credential_id=$env:ES_CREDENTIAL_ID"
$t2 = $LASTEXITCODE
Write-Host ("TIER 2 exit: " + $t2)

Pop-Location

Write-Host "`n==================== PROBE VERDICT ===================="
if ($t1 -ne 0) {
  Write-Host "VERDICT: TIER 1 FAILED -> NOT a TOTP/seed problem. Username/password, PROD/TEST endpoint, OAuth config, or Windows runtime/network/account state is the cause."
} elseif ($t2 -ne 0) {
  Write-Host "VERDICT: TIER 1 passed, TIER 2 FAILED -> credential_id / user / certificate pairing problem (NOT the TOTP seed)."
} else {
  Write-Host "VERDICT: TIER 1 + TIER 2 BOTH PASSED on Windows -> auth-before-TOTP is HEALTHY. The failure is isolated to the sign/TOTP step: focus on TOTP computation, clock, or cert signing state. (This matches SSLcom/ci-images#5: same creds fine off-Windows.)"
}
Write-Host "======================================================"
# Diagnostic only — never fail the job on the probe itself.
exit 0
