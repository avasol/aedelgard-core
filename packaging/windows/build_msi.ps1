# build_msi.ps1 - author a proper Aedelgard Body .msi from the PyInstaller onedir.
#
# Runs on the windows-latest GitHub Actions runner (or any Windows box with the
# .NET SDK). ASCII-only on purpose: PowerShell on the runner mangles non-ASCII
# bytes (em-dashes etc.) into parser errors.
#
# Steps:
#   1. install the WiX v4 CLI as a dotnet tool
#   2. build the .msi from aedelgard.wxs (which harvests the payload via the
#      File element's directory harvest at build time)
#   3. code-sign the .msi. Priority:
#        (a) SSL.com eSigner (EV, cloud-HSM) if ES_* secrets are set  <-- current
#        (b) legacy PFX Authenticode if WINDOWS_CERT_BASE64 is set    <-- fallback
#        (c) unsigned dev build otherwise
#
# Inputs (env):
#   BODY_VERSION           e.g. 1.17.0   (defaults to 0.0.0 for dev builds)
#   -- eSigner (EV cloud signing, preferred) --
#   ES_USERNAME            SSL.com login username
#   ES_PASSWORD            SSL.com login password
#   ES_CREDENTIAL_ID       eSigner credential id (GUID)
#   ES_TOTP_SECRET         eSigner TOTP secret (base32/base64 string)
#   -- legacy PFX (fallback, impossible for EV post-2023) --
#   WINDOWS_CERT_BASE64    base64 of a .pfx code-signing cert  (optional)
#   WINDOWS_CERT_PASSWORD  password for that .pfx              (optional)
#
# Output: dist\Aedelgard-Body-Setup.msi
$ErrorActionPreference = "Stop"

$version = if ($env:BODY_VERSION) { $env:BODY_VERSION } else { "0.0.0" }
Write-Host "Building Aedelgard Body MSI v$version"

$payload = (Resolve-Path "dist\aedelgard-body").Path  # absolute - WiX resolves bindpath relative to the .wxs dir otherwise (WIX8601/8600 = zero files)
if (-not (Test-Path $payload)) {
    throw "PyInstaller output not found at $payload (run pyinstaller first)."
}

# 1. WiX v4 CLI + the Util extension (provides the <Files> directory-harvest element).
dotnet tool install --global wix --version 6.0.2
$env:PATH += ";$env:USERPROFILE\.dotnet\tools"
wix extension add --global WixToolset.Util.wixext/6.0.2

# 2. Build the MSI. The payload directory is harvested by WiX at build time via
#    the Files element in aedelgard.wxs (WiX v4 has built-in harvesting; the
#    standalone heat tool from v3 is gone). PayloadDir is passed as a bind var.
wix build `
    "packaging\windows\aedelgard.wxs" `
    -ext WixToolset.Util.wixext `
    -d "ProductVersion=$version" `
    -b "PayloadDir=$payload" `
    -out "dist\Aedelgard-Body-Setup.msi"

if (-not (Test-Path "dist\Aedelgard-Body-Setup.msi")) {
    throw "wix build did not produce the MSI."
}
# Guard against a green build that harvested zero files (WIX8600) - a real MSI
# carrying the ~167MB ONNX payload is tens of MB; a stub is a few KB.
$msiBytes = (Get-Item "dist\Aedelgard-Body-Setup.msi").Length
if ($msiBytes -lt 10MB) {
    throw "MSI is only $msiBytes bytes - payload harvest produced an empty installer. Check the PayloadDir bindpath."
}
Write-Host "MSI built: dist\Aedelgard-Body-Setup.msi ($([math]::Round($msiBytes/1MB,1)) MB)"

$msi = (Resolve-Path "dist\Aedelgard-Body-Setup.msi").Path

# 3. Code-signing. EV keys are non-exportable and live in SSL.com's cloud HSM,
#    so we sign remotely via CodeSignTool (eSigner). This is the real path for
#    the Millenion AB EV cert. The legacy PFX branch is kept as a harmless
#    fallback for any future OV .pfx; it is impossible for EV.
if ($env:ES_USERNAME -and $env:ES_TOTP_SECRET -and $env:ES_CREDENTIAL_ID) {
    Write-Host "Signing MSI with SSL.com eSigner (EV, cloud HSM)..."

    # Download the pinned CodeSignTool release (self-contained: bundles JDK-11).
    $cstVer = "1.3.2"
    $cstUrl = "https://github.com/SSLcom/CodeSignTool/releases/download/v$cstVer/CodeSignTool-v$cstVer-windows.zip"
    $cstZip = "$env:RUNNER_TEMP\CodeSignTool.zip"
    $cstDir = "$env:RUNNER_TEMP\CodeSignTool"
    Write-Host "Downloading CodeSignTool v$cstVer..."
    Invoke-WebRequest -Uri $cstUrl -OutFile $cstZip
    Expand-Archive -Path $cstZip -DestinationPath $cstDir -Force

    # The zip extracts either into $cstDir directly or a nested folder. Find the .bat.
    $bat = (Get-ChildItem -Path $cstDir -Recurse -Filter "CodeSignTool.bat" |
            Where-Object { $_.FullName -notmatch "__MACOSX" } |
            Select-Object -First 1).FullName
    if (-not $bat) { throw "CodeSignTool.bat not found after extraction." }
    $cstRoot = Split-Path $bat -Parent

    # CodeSignTool signs in place with -override (writes signed file over input).
    Push-Location $cstRoot
    try {
        & .\CodeSignTool.bat sign `
            "-credential_id=$env:ES_CREDENTIAL_ID" `
            "-username=$env:ES_USERNAME" `
            "-password=$env:ES_PASSWORD" `
            "-totp_secret=$env:ES_TOTP_SECRET" `
            "-input_file_path=$msi" `
            "-override"
        if ($LASTEXITCODE -ne 0) { throw "CodeSignTool exited with code $LASTEXITCODE." }
    } finally {
        Pop-Location
    }
    Write-Host "MSI signed via eSigner (Millenion AB EV)."
}
elseif ($env:WINDOWS_CERT_BASE64) {
    Write-Host "Signing MSI with provided PFX certificate (legacy fallback)..."
    $pfx = "$env:RUNNER_TEMP\codesign.pfx"
    [IO.File]::WriteAllBytes($pfx, [Convert]::FromBase64String($env:WINDOWS_CERT_BASE64))
    $signtool = (Get-ChildItem "C:\Program Files (x86)\Windows Kits\10\bin\*\x64\signtool.exe" |
                 Sort-Object FullName | Select-Object -Last 1).FullName
    & $signtool sign `
        /f $pfx `
        /p $env:WINDOWS_CERT_PASSWORD `
        /fd SHA256 `
        /tr "http://timestamp.digicert.com" `
        /td SHA256 `
        $msi
    Remove-Item $pfx -Force
    Write-Host "MSI signed (PFX)."
} else {
    Write-Host "No signing secrets set - shipping UNSIGNED (SmartScreen will warn)."
}
