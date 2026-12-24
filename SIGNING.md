# Podpisywanie kodu (Authenticode)

Bez podpisu Windows pokazuje przy instalatorze **„Nieznany wydawca"** w SmartScreen, a polityki
firmowe (Defender for Endpoint, AppLocker) potrafią zablokować plik bez ostrzeżenia. Podpis cyfrowy
rozwiązuje oba problemy i jest warunkiem wstępnym dla poważnej dystrybucji.

Pipeline jest **gotowy i nieaktywny**: dopóki nie ustawisz sekretów, `build.ps1` drukuje
`[SKIP] Brak konfiguracji podpisu` i wydaje pliki niepodpisane. Nic nie trzeba zmieniać w kodzie,
żeby zacząć podpisywać.

## Wariant A — Azure Trusted Signing (zalecany)

Koszt około 9 USD/mies. plus opłata za podpis; nie trzeba trzymać pliku `.pfx` w sekretach (klucz
zostaje w HSM Azure), a certyfikat jest krótkoterminowy i odnawiany automatycznie — czyli dokładnie
to, czego oczekuje SmartScreen.

Wymagania: konto Azure, zweryfikowana organizacja (musi istnieć co najmniej 3 lata) oraz
zarejestrowany dostawca zasobów `Microsoft.CodeSigning`.

1. Utwórz konto Trusted Signing i **profil certyfikatu** (typ: Public Trust).
2. Zarejestruj aplikację (service principal) i nadaj jej rolę `Trusted Signing Certificate Profile Signer`.
3. Dodaj sekrety repozytorium (`Settings → Secrets and variables → Actions`):

| Sekret | Wartość |
|---|---|
| `AZURE_TS_ENDPOINT` | `https://eus.codesigning.azure.net/` (region Twojego konta) |
| `AZURE_TS_ACCOUNT` | nazwa konta Trusted Signing |
| `AZURE_TS_CERT_PROFILE` | nazwa profilu certyfikatu |
| `AZURE_TS_DLIB_DIR` | opcjonalnie: katalog z `Azure.CodeSigning.Dlib.dll`, jeśli nie chcesz, żeby skrypt pobierał pakiet NuGet |
| `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET` | dane service principala (używane przez dlib) |

## Wariant B — certyfikat PFX (OV/EV)

Klasyczny certyfikat z urzędu (DigiCert, Sectigo, Certum — najtańsze OV to ok. 200–400 USD/rok).
Wady: plik `.pfx` musi być w sekretach, a certyfikat EV nie zawsze pomija SmartScreen od razu
(reputacja buduje się przy pierwszym tysiącu pobrań).

| Sekret | Wartość |
|---|---|
| `WINDOWS_CERT_PFX_BASE64` | wynik `[Convert]::ToBase64String([IO.File]::ReadAllBytes("cert.pfx"))` |
| `WINDOWS_CERT_PASSWORD` | hasło do pliku `.pfx` |

## Co robi pipeline

`scripts/sign-file.ps1` jest wywoływany **dwa razy**: na `VoiceTyper.exe` (zanim Inno Setup
spakuje go do instalatora) i na `VoiceTyper-Setup.exe`. Za każdym razem:

1. wybiera tryb (Azure albo PFX) na podstawie obecnych zmiennych środowiskowych,
2. podpisuje z SHA-256 i **timestampem** (`timestamp.acs.microsoft.com` / `timestamp.digicert.com`),
   dzięki czemu podpis pozostaje ważny po wygaśnięciu certyfikatu,
3. uruchamia `signtool verify /pa` — niepoprawny podpis przerywa build, więc nie da się wydać
   cicho zepsutego pliku.

Podpisanie exe **przed** pakowaniem jest istotne: instalator z niepodpisanym środkiem i tak
uruchomi niepodpisany program.

## Weryfikacja u siebie

```powershell
Get-AuthenticodeSignature .\VoiceTyper-Setup.exe | Format-List Status, SignerCertificate, TimeStamperCertificate
```

Oczekiwane: `Status = Valid`, `TimeStamperCertificate` niepuste.

## Podpisywanie lokalne

```powershell
$env:WINDOWS_CERT_PFX_BASE64 = [Convert]::ToBase64String([IO.File]::ReadAllBytes("cert.pfx"))
$env:WINDOWS_CERT_PASSWORD = "..."
.\build.ps1
```

Albo pomiń podpisywanie całkowicie: `.\build.ps1 -SkipSign`.
