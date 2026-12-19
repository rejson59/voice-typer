param(
    [ValidateSet("all", "prepare", "dependencies", "icon", "model", "exe", "installer")]
    [string]$Stage = "all"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$Project = $PSScriptRoot
$Venv = Join-Path $Project ".build-venv"
$Python = Join-Path $Venv "Scripts\python.exe"
$ModelDir = Join-Path $Project "assets\models\tiny"

if ($env:OS -ne "Windows_NT") {
    throw "VoiceTyper.exe należy budować w 64-bitowym Windows."
}

$IsccPath = $null
if ($Stage -in @("all", "installer")) {
    $IsccCommand = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
    if ($IsccCommand) { $IsccPath = $IsccCommand.Source }
    if (-not $IsccPath) {
        $ProgramFilesX86 = [Environment]::GetFolderPath("ProgramFilesX86")
        $ProgramFiles = [Environment]::GetFolderPath("ProgramFiles")
        $InnoCandidates = @(
            (Join-Path $ProgramFilesX86 "Inno Setup 6\ISCC.exe"),
            (Join-Path $ProgramFiles "Inno Setup 6\ISCC.exe"),
            (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
        )
        $IsccPath = $InnoCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
    }
    if (-not $IsccPath) {
        throw "Brak Inno Setup 6 (ISCC.exe). Zainstaluj Inno Setup 6, aby zbudować instalator z wpisem w menu Start."
    }
}

if ($Stage -in @("all", "prepare", "dependencies")) {
    $DepsHashFile = Join-Path $Venv ".deps-hash"
    $ReqHash = (Get-FileHash -Algorithm SHA256 (Join-Path $Project "requirements.txt")).Hash
    $BuildReqHash = (Get-FileHash -Algorithm SHA256 (Join-Path $Project "build-requirements.txt")).Hash
    $ExpectedDepsHash = "$ReqHash-$BuildReqHash"

    if ((Test-Path $Python) -and (Test-Path $DepsHashFile) -and ((Get-Content $DepsHashFile -Raw).Trim() -eq $ExpectedDepsHash)) {
        Write-Host "Środowisko kompilacyjne jest aktualne (cache trafiony) — pomijam pip install." -ForegroundColor Green
    } else {
        if (-not (Test-Path $Python)) {
            Write-Host "Tworzenie środowiska kompilacyjnego Python..." -ForegroundColor Cyan
            $PythonLauncher = Get-Command "py.exe" -ErrorAction SilentlyContinue
            if ($PythonLauncher) {
                & $PythonLauncher.Source -3.11 -m venv $Venv
            } else {
                $BasePython = Get-Command "python.exe" -ErrorAction SilentlyContinue
                if (-not $BasePython) { throw "Nie znaleziono Python 3.11. Zainstaluj go lub dodaj do PATH." }
                & $BasePython.Source -m venv $Venv
            }
            if ($LASTEXITCODE -ne 0) { throw "Nie udało się utworzyć środowiska Python 3.11." }
        }

        Write-Host "Instalowanie zależności i PyInstallera..." -ForegroundColor Cyan
        & $Python -m pip install --upgrade pip
        if ($LASTEXITCODE -ne 0) { throw "Aktualizacja pip nie powiodła się." }
        & $Python -m pip install -r (Join-Path $Project "build-requirements.txt")
        if ($LASTEXITCODE -ne 0) { throw "Instalacja zależności kompilacyjnych nie powiodła się." }
        Set-Content -Path $DepsHashFile -Value $ExpectedDepsHash -Encoding ascii
    }
}

if ($Stage -in @("all", "prepare", "icon", "model")) {
    if (-not (Test-Path $Python)) {
        throw "Brak środowiska kompilacyjnego. Uruchom najpierw: .\build.ps1 -Stage dependencies"
    }
}

if ($Stage -in @("all", "prepare", "icon")) {
    & $Python (Join-Path $Project "tools\create_icon.py")
    if ($LASTEXITCODE -ne 0) { throw "Nie udało się wygenerować ikony aplikacji." }
    Write-Host "Ikona Windows wygenerowana." -ForegroundColor Green
}

if ($Stage -in @("all", "prepare", "model")) {
    # Wagi publiczne są dołączane do aplikacji, by instalacja działała offline.
    # Whisper tiny/base/small używają vocabulary.txt, a large-v3+ vocabulary.json.
    $RequiredModelFiles = @("config.json", "model.bin", "tokenizer.json")
    $HasVocab = (Test-Path (Join-Path $ModelDir "vocabulary.txt")) -or (Test-Path (Join-Path $ModelDir "vocabulary.json"))
    $NeedsModel = -not $HasVocab
    foreach ($File in $RequiredModelFiles) {
        if (-not (Test-Path (Join-Path $ModelDir $File))) { $NeedsModel = $true }
    }
    if ($NeedsModel) {
        Write-Host "Pobieranie lokalnego modelu Faster-Whisper tiny (wymaga internetu)..." -ForegroundColor Cyan
        New-Item -ItemType Directory -Force -Path $ModelDir | Out-Null
        $env:VOICETYPER_BUNDLE_MODEL_DIR = $ModelDir
        & $Python -c 'import os; from huggingface_hub import snapshot_download; snapshot_download(repo_id="Systran/faster-whisper-tiny", local_dir=os.environ["VOICETYPER_BUNDLE_MODEL_DIR"])'
        $DownloadExit = $LASTEXITCODE
        Remove-Item Env:VOICETYPER_BUNDLE_MODEL_DIR -ErrorAction SilentlyContinue
        if ($DownloadExit -ne 0) { Write-Warning "Pobranie modelu na maszynie budującej nie powiodło się (kod $DownloadExit)." }
    }

    $HasVocab = (Test-Path (Join-Path $ModelDir "vocabulary.txt")) -or (Test-Path (Join-Path $ModelDir "vocabulary.json"))
    $ModelComplete = $HasVocab
    foreach ($File in $RequiredModelFiles) {
        if (-not (Test-Path (Join-Path $ModelDir $File))) { $ModelComplete = $false }
    }
    Remove-Item -Recurse -Force (Join-Path $ModelDir ".cache") -ErrorAction SilentlyContinue
    if ($ModelComplete) {
        Write-Host "Model tiny zostanie dołączony do EXE." -ForegroundColor Green
    } else {
        Write-Warning "Nie udało się pobrać kompletu wag. EXE nadal jest samodzielne; VoiceTyper pobierze model tiny przy pierwszym uruchomieniu (wymagany internet)."
        if (Test-Path $ModelDir) { Remove-Item -Recurse -Force $ModelDir }
    }
}

if ($Stage -in @("prepare", "dependencies", "icon", "model")) { return }

if ($Stage -in @("all", "exe")) {
    if (-not (Test-Path $Python)) {
        throw "Brak środowiska kompilacyjnego. Uruchom najpierw: .\build.ps1 -Stage prepare"
    }
    Write-Host "Budowanie VoiceTyper (onedir bundle, bez konsoli)..." -ForegroundColor Cyan
    Push-Location $Project
    try {
        & $Python -m PyInstaller --clean --noconfirm (Join-Path $Project "VoiceTyper.spec")
        if ($LASTEXITCODE -ne 0) { throw "PyInstaller zakończył się błędem." }
    }
    finally {
        Pop-Location
    }
}

if ($Stage -eq "exe") { return }

if ($Stage -in @("all", "installer")) {
    $Output = Join-Path $Project "dist\VoiceTyper\VoiceTyper.exe"
    if (-not (Test-Path $Output)) { throw "Brak dist\VoiceTyper\VoiceTyper.exe. Najpierw zbuduj aplikację." }
    $Version = "1.0.0"
    $InitFile = Join-Path $Project "voicetyper\__init__.py"
    if (Test-Path $InitFile) {
        $Match = [regex]::Match((Get-Content $InitFile -Raw), '__version__\s*=\s*["'']([^"'']+)["'']')
        if ($Match.Success) { $Version = $Match.Groups[1].Value }
    }
    if ($env:GITHUB_RUN_NUMBER -and ($env:GITHUB_RUN_NUMBER -as [int]) -gt 0) {
        $Parts = $Version.Split('.')
        if ($Parts.Length -ge 2) { $Version = "$($Parts[0]).$($Parts[1]).$($env:GITHUB_RUN_NUMBER)" }
    }
    $SetupCompression = if (-not [string]::IsNullOrWhiteSpace($env:VOICETYPER_SETUP_COMPRESSION)) {
        $env:VOICETYPER_SETUP_COMPRESSION.Trim()
    } else {
        "lzma2/fast"
    }
    Write-Host "Budowanie instalatora z menu Start (wersja $Version, kompresja $SetupCompression)..." -ForegroundColor Cyan
    & $IsccPath "/DAppVersion=$Version" "/DSetupCompression=$SetupCompression" (Join-Path $Project "installer\VoiceTyper.iss")
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup nie zbudował instalatora." }

    $Installer = Join-Path $Project "dist\VoiceTyper-Setup.exe"
    if (-not (Test-Path $Installer)) { throw "Nie znaleziono oczekiwanego instalatora $Installer" }
    $ExeHash = (Get-FileHash -Algorithm SHA256 $Output).Hash.ToLowerInvariant()
    $InstallerHash = (Get-FileHash -Algorithm SHA256 $Installer).Hash.ToLowerInvariant()
    @("$ExeHash  VoiceTyper.exe", "$InstallerHash  VoiceTyper-Setup.exe") | Set-Content -Encoding ascii (Join-Path $Project "dist\SHA256SUMS.txt")
    Write-Host "Gotowe pliki:" -ForegroundColor Green
    Write-Host "  $Output"
    Write-Host "  $Installer"
    Write-Host "Instalator tworzy skrót VoiceTyper w menu Start (tylko dla bieżącego użytkownika)."
}
