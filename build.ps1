$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$Project = $PSScriptRoot
$Venv = Join-Path $Project ".build-venv"
$Python = Join-Path $Venv "Scripts\python.exe"
$ModelDir = Join-Path $Project "assets\models\tiny"

if ($env:OS -ne "Windows_NT") {
    throw "VoiceTyper.exe należy budować w 64-bitowym Windows."
}

$IsccCommand = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
$IsccPath = if ($IsccCommand) { $IsccCommand.Source } else { $null }
if (-not $IsccPath) {
    $InnoCandidates = @(
        (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
        (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
    )
    $IsccPath = $InnoCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $IsccPath) {
    throw "Brak Inno Setup 6 (ISCC.exe). Zainstaluj Inno Setup 6, aby zbudować instalator z wpisem w menu Start."
}

if (-not (Test-Path $Python)) {
    Write-Host "Tworzenie środowiska kompilacyjnego Python..." -ForegroundColor Cyan
    py -3.11 -m venv $Venv
    if ($LASTEXITCODE -ne 0) { throw "Nie udało się utworzyć środowiska. Zainstaluj 64-bitowy Python 3.11." }
}

Write-Host "Instalowanie zależności i PyInstallera..." -ForegroundColor Cyan
& $Python -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw "Aktualizacja pip nie powiodła się." }
& $Python -m pip install -r (Join-Path $Project "build-requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "Instalacja zależności kompilacyjnych nie powiodła się." }
& $Python (Join-Path $Project "tools\create_icon.py")
if ($LASTEXITCODE -ne 0) { throw "Nie udało się wygenerować ikony aplikacji." }

# Bundlujemy domyślny model tiny, aby gotowy EXE działał także offline.
# Wagi są publiczne i pobierane jednorazowo na komputerze budującym.
$RequiredModelFiles = @("config.json", "model.bin", "tokenizer.json", "vocabulary.json")
$NeedsModel = $false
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
    if ($DownloadExit -ne 0) { throw "Pobranie modelu nie powiodło się. Sprawdź połączenie i uruchom build.ps1 ponownie." }
}

foreach ($File in $RequiredModelFiles) {
    if (-not (Test-Path (Join-Path $ModelDir $File))) {
        throw "Brak assets\models\tiny\$File — pobranie modelu jest niekompletne."
    }
}
# Hugging Face stores only download bookkeeping here; model.bin and tokenizer
# assets are the files Faster-Whisper actually needs at runtime.
Remove-Item -Recurse -Force (Join-Path $ModelDir ".cache") -ErrorAction SilentlyContinue

Write-Host "Budowanie VoiceTyper.exe (one-file, bez konsoli)..." -ForegroundColor Cyan
Push-Location $Project
try {
    & $Python -m PyInstaller --clean --noconfirm (Join-Path $Project "VoiceTyper.spec")
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller zakończył się błędem." }
    & $IsccPath (Join-Path $Project "installer\VoiceTyper.iss")
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup nie zbudował instalatora." }
}
finally {
    Pop-Location
}

$Output = Join-Path $Project "dist\VoiceTyper.exe"
$Installer = Join-Path $Project "dist\VoiceTyper-Setup.exe"
if (-not (Test-Path $Output)) { throw "Nie znaleziono oczekiwanego pliku $Output" }
if (-not (Test-Path $Installer)) { throw "Nie znaleziono oczekiwanego instalatora $Installer" }
$ExeHash = (Get-FileHash -Algorithm SHA256 $Output).Hash.ToLowerInvariant()
$InstallerHash = (Get-FileHash -Algorithm SHA256 $Installer).Hash.ToLowerInvariant()
@("$ExeHash  VoiceTyper.exe", "$InstallerHash  VoiceTyper-Setup.exe") | Set-Content -Encoding ascii (Join-Path $Project "dist\SHA256SUMS.txt")
Write-Host "Gotowe pliki:" -ForegroundColor Green
Write-Host "  $Output"
Write-Host "  $Installer"
Write-Host "Instalator tworzy skrót VoiceTyper w menu Start (tylko dla bieżącego użytkownika)."
