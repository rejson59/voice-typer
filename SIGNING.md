# Code signing (Authenticode)

Without a signature, Windows shows **“Unknown publisher”** in SmartScreen for the installer, and
corporate policies (Defender for Endpoint, AppLocker) can block the file without warning. A digital
signature solves both problems and is a prerequisite for serious distribution.

The pipeline is **ready but inactive**: as long as you do not set the secrets, `build.ps1` prints
`[SKIP] No signing configuration` and ships unsigned files. You do not need to change any code to
start signing.

## Option A — Azure Trusted Signing (recommended)

Costs about 9 USD/month plus a signing fee; you do not need to keep a `.pfx` file in secrets (the
key stays in the Azure HSM), and the certificate is short-lived and renewed automatically — exactly
what SmartScreen expects.

Requirements: an Azure account, a verified organization (must exist for at least 3 years) and the
`Microsoft.CodeSigning` resource provider registered.

1. Create a Trusted Signing account and a **certificate profile** (type: Public Trust).
2. Register an application (service principal) and grant it the
   `Trusted Signing Certificate Profile Signer` role.
3. Add the repository secrets (`Settings → Secrets and variables → Actions`):

| Secret | Value |
|---|---|
| `AZURE_TS_ENDPOINT` | `https://eus.codesigning.azure.net/` (the region of your account) |
| `AZURE_TS_ACCOUNT` | Trusted Signing account name |
| `AZURE_TS_CERT_PROFILE` | certificate profile name |
| `AZURE_TS_DLIB_DIR` | optional: directory containing `Azure.CodeSigning.Dlib.dll`, if you do not want the script to download the NuGet package |
| `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET` | service principal credentials (used by the dlib) |

## Option B — PFX certificate (OV/EV)

A classic certificate from a CA (DigiCert, Sectigo, Certum — the cheapest OV is about 200–400
USD/year). Downsides: the `.pfx` file must live in secrets, and an EV certificate does not always
skip SmartScreen immediately (reputation builds with the first thousand downloads).

| Secret | Value |
|---|---|
| `WINDOWS_CERT_PFX_BASE64` | output of `[Convert]::ToBase64String([IO.File]::ReadAllBytes("cert.pfx"))` |
| `WINDOWS_CERT_PASSWORD` | password for the `.pfx` file |

## What the pipeline does

`scripts/sign-file.ps1` is invoked **twice**: on `VoiceTyper.exe` (before Inno Setup packs it into
the installer) and on `VoiceTyper-Setup.exe`. Each time it:

1. selects the mode (Azure or PFX) based on the environment variables present,
2. signs with SHA-256 and a **timestamp** (`timestamp.acs.microsoft.com` / `timestamp.digicert.com`),
   so the signature remains valid after the certificate expires,
3. runs `signtool verify /pa` — an invalid signature aborts the build, so a broken file cannot be
   released silently.

Signing the exe **before** packaging matters: an installer with an unsigned payload still launches an
unsigned program.

## Verify it yourself

```powershell
Get-AuthenticodeSignature .\VoiceTyper-Setup.exe | Format-List Status, SignerCertificate, TimeStamperCertificate
```

Expected: `Status = Valid`, a non-empty `TimeStamperCertificate`.

## Local signing

```powershell
$env:WINDOWS_CERT_PFX_BASE64 = [Convert]::ToBase64String([IO.File]::ReadAllBytes("cert.pfx"))
$env:WINDOWS_CERT_PASSWORD = "..."
.\build.ps1
```

Or skip signing entirely: `.\build.ps1 -SkipSign`.
