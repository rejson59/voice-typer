# Podpisywanie plikow VoiceTyper (Authenticode)
#
# Wywolywany z build.ps1, gdy w srodowisku sa dane certyfikatu. Bez nich skrypt konczy sie kodem 0
# i nic nie robi, dzieki czemu build lokalny i PR-y z fork-ow dzialaja bez sekretow.
#
# Obslugiwane tryby:
#   1) Azure Trusted Signing (zalecane, ~9 USD/mies.)
#      AZURE_TS_ENDPOINT, AZURE_TS_ACCOUNT, AZURE_TS_CERT_PROFILE
#   2) Certyfikat PFX w sekrecie (klasyczny OV/EV)
#      WINDOWS_CERT_PFX_BASE64 (base64 z pliku .pfx), WINDOWS_CERT_PASSWORD
#
# Kazdy podpis jest oznaczony czasem (timestamp), zeby podpis pozostal wazny po wygasnieciu certu.
param(
    [Parameter(Mandatory = $true)][string]$FilePath
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

# 1. Najpierw sprawdzamy konfiguracje: bez sekretow nie ma po co szukac narzedzi ani plikow.
$AzureMode = [bool]($env:AZURE_TS_ENDPOINT -and $env:AZURE_TS_ACCOUNT -and $env:AZURE_TS_CERT_PROFILE)
$PfxMode = [bool]$env:WINDOWS_CERT_PFX_BASE64

if (-not $AzureMode -and -not $PfxMode) {
    Write-Host "  [SKIP] Brak konfiguracji podpisu (AZURE_TS_* lub WINDOWS_CERT_PFX_BASE64) - plik pozostaje niepodpisany"
    exit 0
}

if (-not (Test-Path $FilePath)) {
    throw "Do podpisania: nie znaleziono pliku $FilePath"
}

function Get-SignTool {
    if ($env:SIGNTOOL_PATH -and (Test-Path $env:SIGNTOOL_PATH)) {
        return $env:SIGNTOOL_PATH
    }
    $onPath = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($onPath) {
        return $onPath.Source
    }
    $roots = @()
    if ($env:ProgramFiles -and ${env:ProgramFiles(x86)}) {
        $roots += (Join-Path ${env:ProgramFiles(x86)} "Windows Kits\\10\\bin")
    }
    if ($env:WindowsSdkVerBinPath) {
        $roots += $env:WindowsSdkVerBinPath
    }
    foreach ($root in $roots) {
        if (-not (Test-Path $root)) { continue }
        $found = Get-ChildItem -Path $root -Recurse -Filter signtool.exe -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match "\\\\x64\\\\" } |
            Sort-Object FullName -Descending |
            Select-Object -First 1 -ExpandProperty FullName
        if ($found) {
            return $found
        }
    }
    return $null
}

$Signtool = Get-SignTool
if (-not $Signtool) {
    throw "Nie znaleziono signtool.exe (Windows SDK). Ustaw SIGNTOOL_PATH."
}
Write-Host "==> signtool: $Signtool"

$TempDir = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { [System.IO.Path]::GetTempPath() }

if ($AzureMode) {
    Write-Host "==> Podpisywanie (Azure Trusted Signing): $FilePath" -ForegroundColor Cyan
    $dlib = ""
    if ($env:AZURE_TS_DLIB_DIR) {
        $candidate = Join-Path $env:AZURE_TS_DLIB_DIR "Azure.CodeSigning.Dlib.dll"
        if (Test-Path $candidate) { $dlib = $candidate }
    }
    if (-not $dlib) {
        # Standardowy pakiet NuGet zawiera biblioteke dlib uzywana przez signtool.
        $nuget = Join-Path $TempDir "azure-ts"
        New-Item -ItemType Directory -Force -Path $nuget | Out-Null
        $nupkg = Join-Path $nuget "signing.zip"
        Invoke-WebRequest -Uri "https://www.nuget.org/api/v2/package/Microsoft.Trusted.Signing.Client" -OutFile $nupkg
        Expand-Archive -Path $nupkg -DestinationPath $nuget -Force
        $dlib = Get-ChildItem -Path $nuget -Recurse -Filter "Azure.CodeSigning.Dlib.dll" |
            Select-Object -First 1 -ExpandProperty FullName
        if (-not $dlib) {
            throw "Nie znaleziono Azure.CodeSigning.Dlib.dll w pakiecie Microsoft.Trusted.Signing.Client"
        }
    }
    $metadataPath = Join-Path $TempDir "azure-ts-metadata.json"
    $metadata = @{
        Endpoint               = $env:AZURE_TS_ENDPOINT
        CodeSigningAccountName = $env:AZURE_TS_ACCOUNT
        CertificateProfileName = $env:AZURE_TS_CERT_PROFILE
    } | ConvertTo-Json
    Set-Content -Path $metadataPath -Value $metadata -Encoding UTF8

    & $Signtool sign /v /fd SHA256 /tr "http://timestamp.acs.microsoft.com" /td SHA256 /dlib $dlib /dmdf $metadataPath $FilePath
} else {
    Write-Host "==> Podpisywanie (certyfikat PFX): $FilePath" -ForegroundColor Cyan
    $pfxPath = Join-Path $TempDir "voicetyper-sign.pfx"
    [System.IO.File]::WriteAllBytes($pfxPath, [Convert]::FromBase64String($env:WINDOWS_CERT_PFX_BASE64))
    try {
        & $Signtool sign /v /fd SHA256 /f $pfxPath /p $env:WINDOWS_CERT_PASSWORD /tr "http://timestamp.digicert.com" /td SHA256 $FilePath
    } finally {
        Remove-Item $pfxPath -Force -ErrorAction SilentlyContinue
    }
}

if ($LASTEXITCODE -ne 0) {
    throw "signtool zakonczyl sie kodem $LASTEXITCODE dla $FilePath"
}

# Podpis musi byc wazny i zawierac timestamp, inaczej plik zostanie odrzucony po wygasnieciu certu.
& $Signtool verify /pa /v $FilePath
if ($LASTEXITCODE -ne 0) {
    throw "Weryfikacja podpisu nie powiodla sie dla $FilePath"
}
Write-Host "  [OK] Podpisano i zweryfikowano: $FilePath" -ForegroundColor Green
