# build_msix.ps1 - author a Windows 11-native .msix from the PyInstaller onedir.
#
# Replaces the perMachine WiX MSI. Per-user, no UAC, atomic version-over-version
# upgrade over a RUNNING body (the FilesInUse/.rbf/RestartManager bug class is
# gone by construction). See packaging/windows/MSIX_MIGRATION_SPEC.md.
#
# ASCII-only on purpose: the runner's PowerShell mangles non-ASCII into parser
# errors. Runs on windows-latest (makeappx.exe + signtool.exe ship in the SDK).
#
# Ordering (solves the "Publisher DN must byte-match the EV cert" gotcha):
#   1. eSigner CKA loads the EV cert into the store (a LOAD, not a billed signature).
#   2. Read the cert Subject DN + thumbprint off the store cert.
#   3. Stamp __PUBLISHER_DN__ + __VERSION__ into AppxManifest.xml.
#   4. Lay out the package root, makeappx pack -> unsigned .msix.
#   5. x86 signtool signs the .msix by thumbprint - the ONLY billed cloud
#      signature of the whole build (THE FRUGAL SIGNER, 2026-08-01).
# The inner exe is deliberately NOT cloud-signed: eSigner bills per signature,
# and exe+msix doubled every release's cost (62 releases in July 2026 -> ~$900
# SSL.com invoice). The MSIX package signature is what Windows validates at
# install; the exe rides inside it.
#
# Inputs (env):
#   BODY_VERSION           e.g. 0.4.0  (defaults 0.0.0 for dev builds)
#   ES_USERNAME / ES_PASSWORD / ES_CREDENTIAL_ID / ES_TOTP_SECRET  (eSigner EV)
#
# Output: dist\Aedelgard-Body.msix
$ErrorActionPreference = "Stop"

# ---- THE RUNTIME SEED (SPEC_runtime_seed.md §4) ----------------------------
# The pinned CPython archive + the drone-tool wheels ship INSIDE the package as
# DATA-only bytes. Stage them for this platform's key and demand the shared spec
# carries them: with AEDELGARD_REQUIRE_SEED=1 the spec REFUSES to freeze a Shell
# without its seed (no Shell ships seedless).
$env:AEDELGARD_REQUIRE_SEED = "1"
Write-Host "=== runtime_seed.py (stage the seed) ==="
python packaging/runtime_seed.py --out build\runtime_seed
if ($LASTEXITCODE -ne 0) { throw "runtime_seed.py failed ($LASTEXITCODE)." }

$version = if ($env:BODY_VERSION) { $env:BODY_VERSION } else { "0.0.0" }
# MSIX requires a 4-part version a.b.c.d; append .0.
$msixVersion = "$version.0"
Write-Host "Building Aedelgard Body MSIX v$msixVersion"

$payload = (Resolve-Path "dist\aedelgard-body").Path
if (-not (Test-Path $payload)) {
    throw "PyInstaller output not found at $payload (run pyinstaller first)."
}
$bodyExe = Join-Path $payload "aedelgard-body.exe"
if (-not (Test-Path $bodyExe)) { throw "aedelgard-body.exe not found in payload." }

# Belt and braces: if PyInstaller ran before the seed was staged, the shared spec
# could not embed it. Make sure the packed payload carries runtime_seed/ anyway.
$seedStage = "build\runtime_seed"
$seedInPayload = Join-Path $payload "runtime_seed"
if ((Test-Path $seedStage) -and -not (Test-Path $seedInPayload)) {
    Write-Host "Copying the staged seed into the PyInstaller payload..."
    Copy-Item $seedStage $seedInPayload -Recurse
}

# ---- Locate SDK tools (makeappx, signtool) --------------------------------
function Find-SdkTool($name) {
    # Prefer x64, then x86, then any arch. makeappx/signtool are functionally
    # identical across arch for our use (pack + sign-by-thumbprint); some hosts
    # (e.g. the EC2 signer box) ship only the x86 SDK tools. (2026-07-04)
    foreach ($arch in @("x64","x86","*")) {
        $hit = Get-ChildItem "C:\Program Files (x86)\Windows Kits\10\bin\*\$arch\$name" -ErrorAction SilentlyContinue |
               Sort-Object FullName | Select-Object -Last 1
        if ($hit) { return $hit.FullName }
    }
    throw "$name not found in the Windows SDK (x64/x86/any)."
}
$makeappx = Find-SdkTool "makeappx.exe"
$signtool = Find-SdkTool "signtool.exe"
# eSignerKSP (the CKA CSP) is 32-BIT ONLY: 64-bit signtool cannot open the
# private key ("After Private Key filter, 0 certs were left"). Proven on the
# EC2 signer box 2026-07-04. The CKA .msix sign step MUST use x86 signtool.
function Find-SdkToolX86($name) {
    $hit = Get-ChildItem "C:\Program Files (x86)\Windows Kits\10\bin\*\x86\$name" -ErrorAction SilentlyContinue |
           Sort-Object FullName | Select-Object -Last 1
    if ($hit) { return $hit.FullName }
    return $null
}
$signtoolX86 = Find-SdkToolX86 "signtool.exe"
Write-Host "makeappx: $makeappx"
Write-Host "signtool: $signtool"

# ---- eSigner (EV cloud HSM) sign helpers ----------------------------------
# TWO tools, by file type (learned the hard way, v0.4.1):
#   * CodeSignTool  -> signs exe/dll/msi/jar. It CANNOT sign .msix/.appx
#     ("Unsupported file format for signing - msix"). Used for the inner exe
#     (to harvest the DN) and the .msi.
#   * eSigner CKA + signtool.exe -> the current supported SSL.com path for
#     .msix. CKA (Cloud Key Adapter, successor to the removed eSigner KSP) is a
#     CNG virtual token that LOADS the cert into the store; signtool then signs
#     by /sha1 thumbprint (no /csp or /kc). The old KSP URL 404s -> unsigned.
$script:cstRoot = $null
# NOTE (THE FRUGAL SIGNER, 2026-08-01): Ensure-CodeSignTool / Invoke-EsignerSign
# are no longer called in the build path (each CodeSignTool run = one BILLED
# signature). Retained as proven machinery for exe/msi signing if ever needed —
# reintroducing a call requires explicit operator sign-off.
function Ensure-CodeSignTool {
    if ($script:cstRoot) { return }
    $cstVer = "1.3.2"
    $cstUrl = "https://github.com/SSLcom/CodeSignTool/releases/download/v$cstVer/CodeSignTool-v$cstVer-windows.zip"
    $cstZip = "$env:RUNNER_TEMP\CodeSignTool.zip"
    $cstDir = "$env:RUNNER_TEMP\CodeSignTool"
    Write-Host "Downloading CodeSignTool v$cstVer..."
    Invoke-WebRequest -Uri $cstUrl -OutFile $cstZip
    Expand-Archive -Path $cstZip -DestinationPath $cstDir -Force
    $bat = (Get-ChildItem -Path $cstDir -Recurse -Filter "CodeSignTool.bat" |
            Where-Object { $_.FullName -notmatch "__MACOSX" } |
            Select-Object -First 1).FullName
    if (-not $bat) { throw "CodeSignTool.bat not found after extraction." }
    $script:cstRoot = Split-Path $bat -Parent
    # Resolve java + jar DIRECTLY. We deliberately do NOT call CodeSignTool.bat:
    # its `%*` arg-forwarding runs the args through CMD, which mangles the `/`
    # and `=` in the base64 TOTP secret -> wrong OTP -> "authorization grant is
    # invalid". Calling java.exe straight from PowerShell (& with an arg array)
    # preserves the seed byte-for-byte. (Proven 2026-07-04: the .sh path with
    # $@ signs fine on Linux; the .bat %* path is the only real difference.)
    $script:cstJava = (Get-ChildItem -Path $script:cstRoot -Recurse -Filter "java.exe" |
            Where-Object { $_.FullName -notmatch "__MACOSX" } |
            Select-Object -First 1).FullName
    $script:cstJar = (Get-ChildItem -Path $script:cstRoot -Recurse -Filter "code_sign_tool-*.jar" |
            Where-Object { $_.FullName -notmatch "__MACOSX" } |
            Select-Object -First 1).FullName
    if (-not $script:cstJava) { throw "bundled java.exe not found under $script:cstRoot." }
    if (-not $script:cstJar)  { throw "code_sign_tool jar not found under $script:cstRoot." }
    Write-Host "CodeSignTool java: $script:cstJava"
    Write-Host "CodeSignTool jar:  $script:cstJar"
}

function Invoke-EsignerSign($file) {
    Ensure-CodeSignTool
    # TOTP is time-based; a drifted runner clock makes CodeSignTool compute an OTP
    # for the wrong 30s window -> "authorization grant is invalid". Force a resync
    # immediately before the OAuth call. (Proven 2026-07-04: the identical creds +
    # seed sign successfully from an NTP-synced box; CI lacked the resync.)
    try {
        Start-Service w32time -ErrorAction SilentlyContinue
        w32tm /resync /force 2>&1 | Out-Host
        Write-Host ("Runner UTC after resync: " + (Get-Date).ToUniversalTime().ToString("o"))
    } catch { Write-Host "w32tm resync skipped: $_" }
    # Sign to a separate output dir (SSL.com's documented form; verified working
    # locally) then move the signed file back over the input, preserving the
    # in-place contract the caller expects.
    $outDir = Join-Path $env:RUNNER_TEMP ("essign_" + [IO.Path]::GetRandomFileName())
    New-Item -ItemType Directory -Force -Path $outDir | Out-Null
    # Direct java invocation — PowerShell passes each element of the array to
    # java.exe verbatim, so the `/` and `=` in the TOTP secret are preserved
    # (unlike CodeSignTool.bat's CMD %* forwarding, which corrupts them).
    Push-Location $script:cstRoot
    try {
        & $script:cstJava "-jar" $script:cstJar "sign" `
            "-credential_id=$env:ES_CREDENTIAL_ID" `
            "-username=$env:ES_USERNAME" `
            "-password=$env:ES_PASSWORD" `
            "-totp_secret=$env:ES_TOTP_SECRET" `
            "-input_file_path=$file" `
            "-output_dir_path=$outDir"
        if ($LASTEXITCODE -ne 0) { throw "CodeSignTool exited $LASTEXITCODE signing $file." }
    } finally { Pop-Location }
    $signed = Join-Path $outDir ([IO.Path]::GetFileName($file))
    if (-not (Test-Path $signed)) { throw "CodeSignTool produced no signed output at $signed." }
    Move-Item -Force $signed $file
    Remove-Item -Recurse -Force $outDir -ErrorAction SilentlyContinue
}

# eSigner CKA (Cloud Key Adapter): SSL.com's successor to the retired eSigner
# KSP. It is a CNG provider that acts as a virtual USB token and LOADS the EV
# code-signing cert into the Windows certificate store, so signtool.exe can sign
# .msix by thumbprint (/sha1) with NO /csp or /kc. The old eSignerKSP GitHub repo
# (SSLcom/eSignerKSP) was removed -> its download URL 404s, which silently broke
# MSIX signing (v0.4.1-v0.4.3 shipped unsigned). CKA is the current, supported
# path. Repo: SSLcom/eSignerCKA. Ref: SSL.com CKA + signtool docs.
$script:ckaReady = $false
$script:ckaExe = $null
function Ensure-EsignerCKA {
    if ($script:ckaReady) { return }
    # RECIPE SOURCE: SSL.com's official sample, SSLcom/esigner-sample
    # scripts/eSignerCKA.ps1. Prior versions failed because they diverged from it:
    #   v0.4.4: searched the zip for eSignerCKA.exe (it holds an INSTALLER exe).
    #   v0.4.5/6: searched for "eSignerCKA.exe" - the real binary is
    #             "eSignerCKATool.exe", and the installer needs /CURRENTUSER.
    # This block now mirrors the official recipe verbatim in structure.
    $ckaVer = "1.0.8"
    $ckaUrl = "https://github.com/SSLcom/eSignerCKA/releases/download/v$ckaVer/SSL.COM-eSigner-CKA_$ckaVer.zip"
    $ckaZip = "$env:RUNNER_TEMP\eSigner_CKA_Setup.zip"
    $ckaExtract = "$env:RUNNER_TEMP\eSigner_CKA_extract"
    $installer = "$env:RUNNER_TEMP\eSigner_CKA_Installer.exe"
    $INSTALL_DIR = "$env:RUNNER_TEMP\eSignerCKA"
    $masterKey = "$env:RUNNER_TEMP\cka_master.key"

    Write-Host "Downloading eSigner CKA v$ckaVer..."
    Invoke-WebRequest -OutFile $ckaZip $ckaUrl
    if (Test-Path $ckaExtract) { Remove-Item $ckaExtract -Recurse -Force }
    Expand-Archive -Force -Path $ckaZip -DestinationPath $ckaExtract
    Remove-Item $ckaZip -Force
    if (Test-Path $installer) { Remove-Item $installer -Force }
    # The zip holds the real installer .exe AND a macOS AppleDouble stub under
    # __MACOSX (e.g. "._SSL.COM eSigner CKA_....exe", ~184 bytes) which is NOT a
    # valid Windows PE. A naive "$ckaExtract\*\*.exe" glob can grab the stub and
    # fail with "not a valid application for this OS platform" (v0.4.7 bug).
    # Select the LARGEST .exe that is not under __MACOSX -> the true installer.
    $realInstaller = Get-ChildItem -Path $ckaExtract -Recurse -Filter "*.exe" |
                     Where-Object { $_.FullName -notmatch "__MACOSX" } |
                     Sort-Object Length -Descending | Select-Object -First 1
    if (-not $realInstaller) { throw "No CKA installer .exe found under $ckaExtract." }
    Move-Item -Destination $installer -Path $realInstaller.FullName -Force
    New-Item -ItemType Directory -Force -Path $INSTALL_DIR | Out-Null

    # Install (official flags: /CURRENTUSER is REQUIRED for the silent install to
    # place eSignerCKATool.exe under the /DIR we choose).
    Write-Host "Installing eSigner CKA to $INSTALL_DIR ..."
    & $installer /CURRENTUSER /VERYSILENT /SUPPRESSMSGBOXES /DIR="$INSTALL_DIR" | Out-Null
    Remove-Item $installer -Force

    # The real tool is eSignerCKATool.exe (NOT eSignerCKA.exe).
    $ckaTool = Join-Path $INSTALL_DIR "eSignerCKATool.exe"
    if (-not (Test-Path $ckaTool)) {
        # Fallback: find it under the install dir if the layout nested it.
        $hit = Get-ChildItem -Path $INSTALL_DIR -Recurse -Filter "eSignerCKATool.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($hit) { $ckaTool = $hit.FullName }
    }
    if (-not (Test-Path $ckaTool)) { throw "eSignerCKATool.exe not found under $INSTALL_DIR after install." }
    Write-Host "eSignerCKATool.exe: $ckaTool"

    # Configure with the EV credentials. -mode product = production HSM (the
    # official sample uses 'sandbox' for its demo cert; ours is a real EV cert).
    # ORDER MATTERS (proven 2026-07-04): unload FIRST to purge stale imports whose
    # private-key handles are dead, THEN config, THEN load. The old order
    # (config -> unload -> load) left "already imported" certs that pass every
    # signtool filter except Private Key -> "No certificates were found".
    Write-Host "Purging stale CKA imports (unload first)..."
    & $ckaTool unload | Out-Host
    Write-Host "Configuring eSigner CKA (product mode)..."
    $cfgOut = (& $ckaTool config -mode "product" -user "$env:ES_USERNAME" -pass "$env:ES_PASSWORD" -totp "$env:ES_TOTP_SECRET" -key "$masterKey" -r 2>&1 | Out-String)
    Write-Host $cfgOut
    # SUBSTANCE CHECK, not exit-code check: config can exit 0 while failing.
    # ("Signing credentials not configured" alone = noise; the success line is the truth.)
    if ($LASTEXITCODE -ne 0 -or $cfgOut -notmatch "Configuration successful") {
        throw "eSignerCKATool config did not report 'Configuration successful' (exit $LASTEXITCODE)."
    }
    & $ckaTool load
    if ($LASTEXITCODE -ne 0) { throw "eSignerCKATool load exited $LASTEXITCODE." }
    # SUBSTANCE CHECK: the EV cert must sit in the store with a LIVE private key.
    $live = Get-ChildItem Cert:\CurrentUser\My | Where-Object { $_.HasPrivateKey }
    if ($script:certThumbprint) {
        $live = $live | Where-Object { $_.Thumbprint -eq $script:certThumbprint }
    }
    if (-not $live) {
        Get-ChildItem Cert:\CurrentUser\My | ForEach-Object { Write-Host ("  store: " + $_.Thumbprint + " HasPrivateKey=" + $_.HasPrivateKey) }
        throw "CKA load left no store cert with a live private key (thumbprint filter: $script:certThumbprint)."
    }
    Write-Host "eSigner CKA cert loaded with live private key: $(($live | Select-Object -First 1).Thumbprint)"
    $script:ckaReady = $true
}

function Invoke-CkaSignMsix($file) {
    Ensure-EsignerCKA
    # CKA has loaded the EV cert into the store, so signtool selects it by the
    # SHA1 thumbprint we harvested off the signed inner exe (unambiguous). No
    # /csp or /kc needed - the cert is a normal store cert now. Timestamp via SSL.com.
    if (-not $script:certThumbprint) {
        throw "No cert thumbprint harvested from the signed exe - cannot select the CKA cert for signtool."
    }
    # x86 signtool REQUIRED here: eSignerKSP is a 32-bit CSP; x64 signtool
    # fails the private-key filter and never reaches the cloud key.
    $stCka = if ($signtoolX86) { $signtoolX86 } else { $signtool }
    Write-Host "CKA signtool: $stCka"
    & $stCka sign /debug /fd sha256 `
        /tr "http://ts.ssl.com" /td sha256 `
        /sha1 "$script:certThumbprint" `
        "$file"
    if ($LASTEXITCODE -ne 0) { throw "signtool (eSigner CKA) exited $LASTEXITCODE signing $file." }
}

$haveEsigner = $env:ES_USERNAME -and $env:ES_TOTP_SECRET -and $env:ES_CREDENTIAL_ID

# ---- Step 1+2: harvest the Publisher DN from the CKA-loaded store cert -----
# THE FRUGAL SIGNER (2026-08-01): the inner exe is NO LONGER cloud-signed.
# CKA's load places the EV cert (with live private-key handle) in the store;
# DN + thumbprint are read from there. Zero cloud signatures spent here.
if ($haveEsigner) {
    Write-Host "Loading EV cert via eSigner CKA to harvest the Subject DN (no cloud signature spent)..."
    Ensure-EsignerCKA
    $evCert = Get-ChildItem Cert:\CurrentUser\My |
              Where-Object { $_.HasPrivateKey -and $_.Subject -match "Millenion AB" } |
              Sort-Object NotAfter -Descending | Select-Object -First 1
    if (-not $evCert) { throw "CKA load left no Millenion AB cert with a live private key in the store." }
    $publisherDn = $evCert.Subject
    if (-not $publisherDn) { throw "Empty Subject DN on the CKA store cert." }
    $script:certThumbprint = $evCert.Thumbprint
    Write-Host "Harvested Publisher DN: $publisherDn"
    Write-Host "Harvested cert thumbprint: $script:certThumbprint"
} else {
    # Dev/unsigned build: use a self-consistent test DN so makeappx succeeds.
    # This package will NOT install on a normal machine (no trusted signer) - it
    # is only for local structural validation of the manifest + layout.
    $publisherDn = "CN=Aedelgard Dev, O=Millenion AB, C=SE"
    Write-Host "No eSigner secrets - DEV build with placeholder DN: $publisherDn"
}

# ---- Step 3: stamp the manifest -------------------------------------------
$msixSrc = "packaging\windows\msix"
$stageRoot = "dist\aedelgard-body-msix-root"
if (Test-Path $stageRoot) { Remove-Item $stageRoot -Recurse -Force }
New-Item -ItemType Directory -Path $stageRoot | Out-Null

# Lay out: manifest at root, Assets\, and the onedir under aedelgard-body\.
$manifestTemplate = Get-Content (Join-Path $msixSrc "AppxManifest.xml") -Raw
# XML-escape the DN (it can contain no special chars normally, but be safe).
$dnEscaped = $publisherDn -replace '&','&amp;' -replace '<','&lt;' -replace '>','&gt;' -replace '"','&quot;'
$manifest = $manifestTemplate.Replace("__PUBLISHER_DN__", $dnEscaped).Replace("__VERSION__", $msixVersion)
Set-Content -Path (Join-Path $stageRoot "AppxManifest.xml") -Value $manifest -Encoding UTF8

# ---- Step 3b: INPUT-STRING CHECK (thread 3) -------------------------------
# Cross-validate the strings that a silent bug can corrupt: leftover template
# tokens, a Publisher DN that is not our org, a version that does not match the
# tag, and the DisplayName vs the download copy. This is the guard against the
# v0.4.1-class failure (a green build that shipped a broken package). Runs on
# the STAMPED manifest, before packing.
Write-Host "Input-string check on the stamped manifest..."
[xml]$stamped = Get-Content (Join-Path $stageRoot "AppxManifest.xml") -Raw
$idNode  = $stamped.Package.Identity
$propNode = $stamped.Package.Properties

# 1) No leftover template tokens anywhere.
if ($manifest -match "__PUBLISHER_DN__" -or $manifest -match "__VERSION__") {
    throw "Manifest still contains a template token (__PUBLISHER_DN__/__VERSION__) - stamping failed."
}
# 2) Version must be the 4-part we computed and match the tag-derived version.
if ($idNode.Version -ne $msixVersion) {
    throw "Manifest Version '$($idNode.Version)' != expected '$msixVersion'."
}
if ($idNode.Version -notmatch '^\d+\.\d+\.\d+\.\d+$') {
    throw "Manifest Version '$($idNode.Version)' is not a 4-part a.b.c.d."
}
# 3) Publisher must be a real DN. On a signed build it MUST byte-match the cert
#    DN we harvested and must name our org.
if ($haveEsigner) {
    if ($idNode.Publisher -ne $dnEscaped) {
        throw "Manifest Publisher does not byte-match the harvested cert DN. Package would not install."
    }
    if ($idNode.Publisher -notmatch 'Millenion AB') {
        throw "Manifest Publisher '$($idNode.Publisher)' does not name Millenion AB - wrong cert?"
    }
}
# 4) DisplayName sanity + cross-check against the site download copy if present.
$expectDisplay = "Aedelgard Body"
if ($propNode.DisplayName -ne $expectDisplay) {
    throw "Manifest DisplayName '$($propNode.DisplayName)' != expected '$expectDisplay'."
}
$copyFile = "packaging\windows\DOWNLOAD_COPY.txt"
if (Test-Path $copyFile) {
    $copy = Get-Content $copyFile -Raw
    foreach ($needle in @($expectDisplay, $version)) {
        if ($copy -notmatch [regex]::Escape($needle)) {
            throw "Download copy ($copyFile) is missing '$needle' - manifest and site copy disagree."
        }
    }
    Write-Host "  download copy agrees on DisplayName + version."
}
Write-Host "  Identity Name : $($idNode.Name)"
Write-Host "  Publisher     : $($idNode.Publisher)"
Write-Host "  Version       : $($idNode.Version)"
Write-Host "  DisplayName   : $($propNode.DisplayName)"
Write-Host "Input-string check PASSED."

Copy-Item (Join-Path $msixSrc "Assets") (Join-Path $stageRoot "Assets") -Recurse
Copy-Item $payload (Join-Path $stageRoot "aedelgard-body") -Recurse

# ---- Step 4: pack ----------------------------------------------------------
$msix = "dist\Aedelgard-Body.msix"
if (Test-Path $msix) { Remove-Item $msix -Force }
& $makeappx pack /d $stageRoot /p $msix /overwrite
if ($LASTEXITCODE -ne 0) { throw "makeappx pack failed ($LASTEXITCODE)." }
if (-not (Test-Path $msix)) { throw "makeappx did not produce the .msix." }

# Sanity: a real package carrying the ~167MB payload is tens of MB.
$msixBytes = (Get-Item $msix).Length
if ($msixBytes -lt 10MB) {
    throw "MSIX is only $msixBytes bytes - payload was not packed. Check the stage layout."
}
Write-Host "MSIX packed: $msix ($([math]::Round($msixBytes/1MB,1)) MB)"

# ---- Step 5: sign the .msix (eSigner CKA + signtool — NOT CodeSignTool) -----
if ($haveEsigner) {
    Write-Host "Signing the .msix via eSigner CKA + signtool (Millenion AB EV)..."
    Invoke-CkaSignMsix ((Resolve-Path $msix).Path)
    # HARD verify: the package must now carry a signature. A NotSigned status
    # here means the fix regressed — fail the build rather than ship an
    # uninstallable package (the v0.4.1 failure mode).
    $msixSig = Get-AuthenticodeSignature $msix
    Write-Host "MSIX signature status: $($msixSig.Status)"
    if ($msixSig.Status -eq "NotSigned") {
        throw "MSIX is NotSigned after CKA signing - refusing to ship an uninstallable package."
    }
    if (-not $msixSig.SignerCertificate) {
        throw "MSIX carries no signer certificate after signing."
    }
    Write-Host "MSIX built + SIGNED: $msix  (signer: $($msixSig.SignerCertificate.Subject))"
} else {
    Write-Host "No signing secrets - .msix is UNSIGNED (will not install without a trusted signer)."
}
