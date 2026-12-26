# VoiceTyper Rust Release Build, Verification & Installer Script
# Reads ALL product metadata from product.json (Single Source of Truth).
param(
    [switch]$SkipInstaller,
    [switch]$SkipTests,
    [switch]$NoLocalWhisper,
    [switch]$SkipSign
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Meta = Get-Content (Join-Path $Root "product.json") -Raw -Encoding UTF8 | ConvertFrom-Json

# CI publishes one release per build ("v2.4.0-build.120"). The run number is embedded into the
# binary and the manifest so the updater can offer a rebuild of the same semantic version.
$BuildNumber = 0
if ($env:GITHUB_RUN_NUMBER -and ($env:GITHUB_RUN_NUMBER -match '^\d+$')) {
    $BuildNumber = [int]$env:GITHUB_RUN_NUMBER
}
$env:VOICETYPER_BUILD = "$BuildNumber"
Write-Host "==> Building $($Meta.name) v$($Meta.version) build $BuildNumber (Rust Release)" -ForegroundColor Cyan

# Ensure LLVM/libclang is discoverable for whisper-rs bindgen on Windows
if (-not $env:LIBCLANG_PATH) {
    $llvmBin = "C:\Program Files\LLVM\bin"
    if (Test-Path $llvmBin) {
        $env:LIBCLANG_PATH = $llvmBin
        Write-Host "Using LIBCLANG_PATH=$llvmBin"
    }
}

$CargoArgs = @()

# Reproducible dependency resolution: VoiceTyper is an application, so Cargo.lock belongs to the
# repository. CI commits it on the first run; every later build must not silently pick new versions.
if (-not (Test-Path (Join-Path $Root "Cargo.lock"))) {
    Write-Host "==> Cargo.lock missing - resolving dependencies once" -ForegroundColor Yellow
    & cargo generate-lockfile
    if ($LASTEXITCODE -ne 0) { throw "cargo generate-lockfile failed with exit code $LASTEXITCODE" }
}
$CargoArgs += "--locked"

if ($NoLocalWhisper) {
    $CargoArgs += "--no-default-features"
}
# GPU (Vulkan) inference: CI installs the Vulkan SDK and sets VOICETYPER_GPU=1, so the published
# installer carries the Vulkan engine and falls back to the CPU on machines without a usable GPU.
if ($env:VOICETYPER_GPU -eq "1") {
    Write-Host "==> GPU build enabled (cargo feature gpu-vulkan)" -ForegroundColor Cyan
    if (-not $env:VULKAN_SDK) {
        throw "VOICETYPER_GPU=1 but VULKAN_SDK is not set"
    }
    $CargoArgs += @("--features", "gpu-vulkan")
}

if (-not $SkipTests) {
    Write-Host "==> Running cargo test" -ForegroundColor Cyan
    & cargo test @CargoArgs
    if ($LASTEXITCODE -ne 0) { throw "cargo test failed with exit code $LASTEXITCODE" }
}

Write-Host "==> Running cargo build --release" -ForegroundColor Cyan
& cargo build --release @CargoArgs
if ($LASTEXITCODE -ne 0) { throw "cargo build --release failed with exit code $LASTEXITCODE" }

$ExePath = Join-Path $Root "target\release\$($Meta.exe_name)"

# GPU builds link vulkan-1.dll at load time. Bundling the SDK's redistributable loader next to the
# exe keeps VoiceTyper startable on machines where no graphics driver installed the system copy;
# without a usable GPU/driver whisper.cpp simply falls back to the CPU.
$VulkanLoaderPath = ""
if ($env:VOICETYPER_GPU -eq "1") {
    # The loader's location differs between SDK releases: usually Bin., sometimes deeper in the
    # tree, and any machine with a graphics driver also has a system copy. Try all of them before
    # shipping without it (which would make the exe unrunnable where the system copy is missing).
    $LoaderCandidates = @()
    if ($env:VULKAN_LOADER) { $LoaderCandidates += $env:VULKAN_LOADER }
    if ($env:VULKAN_SDK) {
        $LoaderCandidates += (Join-Path $env:VULKAN_SDK "Bin\vulkan-1.dll")
        $LoaderCandidates += (Join-Path $env:VULKAN_SDK "Bin32\vulkan-1.dll")
        $DeepHit = Get-ChildItem -Path $env:VULKAN_SDK -Recurse -Filter "vulkan-1.dll" -ErrorAction SilentlyContinue |
            Select-Object -First 1 -ExpandProperty FullName
        if ($DeepHit) { $LoaderCandidates += $DeepHit }
    }
    $LoaderCandidates += (Join-Path $env:SystemRoot "System32\vulkan-1.dll")
    $LoaderCandidates += (Join-Path $env:SystemRoot "SysWOW64\vulkan-1.dll")
    $LoaderSource = $LoaderCandidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
    if ($LoaderSource) {
        Copy-Item $LoaderSource (Join-Path $Root "target\release\vulkan-1.dll") -Force
        $VulkanLoaderPath = $LoaderSource
        Write-Host "  [OK] Bundled Vulkan loader ($LoaderSource)"
    } else {
        Write-Host "  [WARN] vulkan-1.dll not found (SDK: $env:VULKAN_SDK) - relying on the system loader" -ForegroundColor Yellow
    }
}
if (-not (Test-Path $ExePath)) {
    throw "Expected executable not found: $ExePath"
}

$ExeSizeMb = [Math]::Round((Get-Item $ExePath).Length / 1MB, 2)
Write-Host "==> Built $ExePath ($ExeSizeMb MB)" -ForegroundColor Green

# Sign before packaging: the installer must carry the signed executable, otherwise SmartScreen flags
# the installed app even when the setup itself is signed. Without signing secrets this is a no-op.
if (-not $SkipSign) {
    & (Join-Path $Root "scripts\sign-file.ps1") -FilePath $ExePath
    if ($LASTEXITCODE -ne 0) { throw "Podpisywanie exe nie powiodlo sie (kod $LASTEXITCODE)" }
}

# 1. Verify PE Subsystem == Windows GUI (2) — no stray console window
$Bytes = [System.IO.File]::ReadAllBytes($ExePath)
$PeOffset = [BitConverter]::ToInt32($Bytes, 0x3C)
$OptOffset = $PeOffset + 24
$Subsystem = [BitConverter]::ToUInt16($Bytes, $OptOffset + 68)
if ($Subsystem -ne 2) {
    throw "PE Subsystem check failed: expected 2 (Windows GUI), got $Subsystem"
}
Write-Host "  [OK] PE Subsystem = 2 (Windows GUI, no console window)"

# 2. Verify embedded VersionInfo matches product.json
$VerInfo = (Get-Item $ExePath).VersionInfo
if ($VerInfo.ProductName -ne $Meta.name) {
    throw "VersionInfo ProductName mismatch: '$($VerInfo.ProductName)' != '$($Meta.name)'"
}
if ($VerInfo.CompanyName -ne $Meta.publisher) {
    throw "VersionInfo CompanyName mismatch: '$($VerInfo.CompanyName)' != '$($Meta.publisher)'"
}
if ($VerInfo.LegalCopyright -ne $Meta.copyright) {
    throw "VersionInfo LegalCopyright mismatch: '$($VerInfo.LegalCopyright)' != '$($Meta.copyright)'"
}
if (-not $VerInfo.ProductVersion.StartsWith($Meta.version)) {
    throw "VersionInfo ProductVersion mismatch: '$($VerInfo.ProductVersion)' != '$($Meta.version)'"
}
Write-Host "  [OK] VersionInfo verified ($($VerInfo.ProductName) $($VerInfo.ProductVersion) by $($VerInfo.CompanyName))"

# 3. Verify embedded application icon in .exe
Add-Type -AssemblyName System.Drawing
$ExtractedIcon = [System.Drawing.Icon]::ExtractAssociatedIcon($ExePath)
if ($null -eq $ExtractedIcon -or $ExtractedIcon.Width -lt 16) {
    throw "Failed to extract embedded application icon from $ExePath"
}
$ExtractedIcon.Dispose()
Write-Host "  [OK] Embedded .ico icon present in $($Meta.exe_name)"

# 4. Automated post-build runtime verification:
#    - Startup + LocalAppData config/log creation
#    - Single-instance named mutex blocks duplicate instance
#    - Zero [ERROR] lines in LocalAppData log & zero files written beside .exe
$DataDir = Join-Path $env:LOCALAPPDATA $Meta.data_dir_name
$LogFile = Join-Path $DataDir "logs\voicetyper.log"
if (Test-Path $LogFile) { Remove-Item $LogFile -Force }

Write-Host "==> Running post-build smoke test & single-instance lock verification" -ForegroundColor Cyan
$First = Start-Process -FilePath $ExePath -ArgumentList "--smoke-test --hold-ms 2500" -PassThru
Start-Sleep -Milliseconds 600
$Second = Start-Process -FilePath $ExePath -ArgumentList "--smoke-test" -PassThru -Wait
$First.WaitForExit(10000) | Out-Null

if ($Second.ExitCode -ne 10) {
    throw "Single-instance check failed: second instance exited with $($Second.ExitCode) instead of 10 (blocked)"
}
if ($First.ExitCode -ne 0) {
    throw "Primary smoke-test instance failed with exit code $($First.ExitCode)"
}
Write-Host "  [OK] Single-instance mutex verified (1st=0, 2nd=10 blocked)"

$ConfigFile = Join-Path $DataDir "config.json"
if (-not (Test-Path $ConfigFile)) { throw "Expected config in LocalAppData: $ConfigFile" }
if (-not (Test-Path $LogFile)) { throw "Expected log file in LocalAppData: $LogFile" }
if (Test-Path (Join-Path (Split-Path $ExePath) "config.json")) {
    throw "Forbidden: config.json was written beside the .exe!"
}
$LogContent = Get-Content $LogFile -Raw -Encoding UTF8
if ($LogContent -match "\[ERROR\]") {
    throw "Unexpected [ERROR] entry found in log file:`n$LogContent"
}
Write-Host "  [OK] LocalAppData config & log verified with 0 errors"

# 5. Build Inno Setup installer + SHA256SUMS.txt + update-manifest.json
$DistDir = Join-Path $Root "dist"
New-Item -ItemType Directory -Force -Path $DistDir | Out-Null
Copy-Item $ExePath (Join-Path $DistDir $Meta.exe_name) -Force
if ($VulkanLoaderPath) {
    Copy-Item $VulkanLoaderPath (Join-Path $DistDir "vulkan-1.dll") -Force
}

if (-not $SkipInstaller) {
    $Iscc = (Get-Command iscc.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source)
    if (-not $Iscc) {
        $Candidates = @(
            "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
            "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
            "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
        )
        $Iscc = $Candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
    }
    if (-not $Iscc) {
        throw "Inno Setup 6 (ISCC.exe) not found. Install Inno Setup 6 or pass -SkipInstaller."
    }

    $AppIdEscaped = "{" + $Meta.installer_guid
    Write-Host "==> Building installer with Inno Setup ($Iscc)" -ForegroundColor Cyan
    & $Iscc `
        "/DAppName=$($Meta.name)" `
        "/DAppIdValue=$AppIdEscaped" `
        "/DAppVersion=$($Meta.version)" `
        "/DAppPublisher=$($Meta.publisher)" `
        "/DAppCopyright=$($Meta.copyright)" `
        "/DAppUrl=$($Meta.website_url)" `
        "/DAppExeName=$($Meta.exe_name)" `
        "/DAppShortcutName=$($Meta.shortcut_name)" `
        "/DAppUninstallName=$($Meta.uninstall_name)" `
        "/DAppDataDirName=$($Meta.data_dir_name)" `
        "/DOutputBaseName=$($Meta.installer_base_name)" `
        "/DVulkanLoaderPath=$VulkanLoaderPath" `
        (Join-Path $Root "installer\VoiceTyper.iss")
    if ($LASTEXITCODE -ne 0) { throw "ISCC.exe failed with exit code $LASTEXITCODE" }

    $SetupExe = Join-Path $DistDir "$($Meta.installer_base_name).exe"
    if (-not $SkipSign) {
        & (Join-Path $Root "scripts\sign-file.ps1") -FilePath $SetupExe
        if ($LASTEXITCODE -ne 0) { throw "Podpisywanie instalatora nie powiodlo sie (kod $LASTEXITCODE)" }
    }
    $SetupHash = (Get-FileHash -Path $SetupExe -Algorithm SHA256).Hash.ToLowerInvariant()
    $BinHash = (Get-FileHash -Path (Join-Path $DistDir $Meta.exe_name) -Algorithm SHA256).Hash.ToLowerInvariant()
    $SetupSize = (Get-Item $SetupExe).Length

    @(
        "$SetupHash  $($Meta.installer_base_name).exe"
        "$BinHash  $($Meta.exe_name)"
    ) | Set-Content -Path (Join-Path $DistDir "SHA256SUMS.txt") -Encoding ASCII

    $ManifestObj = [ordered]@{
        name         = $Meta.name
        version      = $Meta.version
        build        = $BuildNumber
        download_url = "https://github.com/$($Meta.repo_slug)/releases/latest/download/$($Meta.installer_base_name).exe"
        sha256       = $SetupHash
        size_bytes   = $SetupSize
        published_at = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
        notes        = "Natywne wydanie VoiceTyper $($Meta.version) (build $BuildNumber) w Rust dla Windows x64: chmura Groq (whisper-large-v3-turbo) jako pierwszy wybor - jak dyktowanie w klawiaturach mobilnych (GoBart): ~1 s odpowiedzi, zero duzych plikow na dysku; usuniecie lokalnych modeli jednym kliknieciem; onboarding z wyborem silnika. Wczesniejszy 2.12.0: terminy per aplikacja w promptcie modelu, nauka z korekt, tygodniowy raport zaoszczedzonego czasu. (2.11.0): podpisywanie kodu. (2.10.0): Cargo.lock + --locked."
    }
    $ManifestObj | ConvertTo-Json -Depth 4 | Set-Content -Path (Join-Path $DistDir "update-manifest.json") -Encoding UTF8

    Write-Host "==> Installer ready: $SetupExe (SHA-256: $SetupHash)" -ForegroundColor Green
}
