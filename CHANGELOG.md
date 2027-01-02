# Changelog — VoiceTyper

All notable changes to this project. The format is loosely based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versioning follows
[Semantic Versioning](https://semver.org/). Every release has a build number
(`vX.Y.Z-build.N`) — the updater also offers a newer build within the same semantic version.

## [2.13.0] — cloud as the first choice

### Added
- **Groq Whisper Cloud is now the first STT option** in the settings
  (`whisper-large-v3-turbo` — like dictation in mobile keyboards: ~1 s response, high Polish
  quality, no large files on disk). Local STT engines (whisper.cpp, faster-whisper-server) remain
  in the menu as side paths, and Offline stays clearly highlighted.
- **First-run onboarding** — a new engine-selection step: one click to choose Groq Cloud (recommended)
  or offline with a downloaded local model. You fill in the Groq key later under Speech & AI.
- **Disk without large files** — when a cloud engine is active, the local models card shows the total
  space used (files / MB) and offers **delete everything in one click** (double click as
  confirmation), so local models do not linger after switching to the cloud.
- Downloading a local model switches the engine to offline (offline intent) — so there are no
  conflicting signals after installation.

## [2.12.0] — per-app context and learning from corrections

### Added
- `AppProfile.terms`: a list of terms (max 12, 40 characters each) injected into the model prompt
  **before** the personal dictionary, only when the window matches the profile. `profile_terms`
  (transient state) goes into `stt_context_terms()` as the first category — the hint only works in
  the matching window. `parse_term_list()` normalizes the text (trim, case-insensitive dedupe,
  limits).
- A **Terms** field in the profile editor with a counter showing how many terms actually enter the
  prompt.
- Profile templates ship with example terms (Slack/Teams → `Slack, Teams, Discord`; editor →
  `commit, rebase, null, None`).
- Learning from corrections in documents: a word typed as a correction to text inserted by the app
  (within 30 s of insertion, with no dictionary match) goes to approval immediately instead of
  waiting for three independent occurrences. Net effect: a correction to app-inserted text is
  remembered instantly.
- A weekly “Saved time” report on the dashboard: a “This week” chip plus a breakdown (dictations,
  words, time saved) for the current ISO week, with a lazy reset after the week has passed.

### Fixed
- “Add for <application>” used to create duplicates on every click. It now checks existing profiles
  (matching by process name), shows an `Info` banner when the profile already exists, and informs you
  to fill in the terms in the editor after adding one.

## [2.11.0] — code signing

### Added
- `scripts/sign-file.ps1`: Authenticode signing in two variants — Azure Trusted Signing (key in an
  HSM, short-lived certificate renewed automatically) and a PFX certificate from secrets.
- The exe is signed **before** being packed into the installer, every signature has a timestamp, and
  `signtool verify /pa` aborts the build when the signature is invalid.
- `SIGNING.md`: instructions for configuring both variants, a secret table, and local verification.
- A new `build.ps1 -SkipSign` switch for local builds.

### Note
Without the secrets configured, the build behaves exactly as before (unsigned files, the log contains
`[SKIP] No signing configuration`).

## [2.10.0] — release hygiene

### Added
- `Cargo.lock` in the repository: CI generates it on the first build and commits it, and every later
  build uses `--locked`, so a dependency update never happens “in passing”.
- Dependabot (cargo + GitHub Actions): weekly grouped PRs, ignoring major bumps for `egui`,
  `eframe`, `whisper-rs`/`whisper-rs-sys` (these need manual audio and UI testing).
- `cargo clippy` and `cargo audit` in CI in **advisory** mode — reports and warnings without
  blocking the release, ready to be tightened once the backlog is cleared.
- This file.

## [2.9.0] — everyday conveniences

### Added
- One-click download of missing Ollama models (`POST /api/pull` on a background thread, the model
  list refreshes when it finishes).
- “Test key” next to the Groq key field (STT and AI polish) — a model-list request, no audio.
- Portable export/import of the dictionary and profiles (JSON without keys, statistics or history);
  the import merges and never removes existing entries.
- “Copy diagnostics”: version, engine, model, GPU mode, RTF and the last 40 log entries to the
  clipboard.

### Fixed
- Importing a configuration backup dropped the `faster_whisper_api_key` key.

## [2.8.0] — alternative STT engine

### Added
- `faster-whisper-server (local)` engine: OpenAI API (`/v1/audio/transcriptions`) and whisper.cpp
  (`/inference`) support behind a single base URL.
- Auto-detection of the server on ports 8000/8001/8080 and a connection test with a model list.
- Optional server API key, encrypted with DPAPI.

## [2.7.0] — GPU (Vulkan)

### Added
- `gpu-vulkan` feature: the installer carries the Vulkan engine, and whisper.cpp falls back to the
  CPU by itself when no card is available — one installer for every machine.
- `vulkan-1.dll` bundled with the installer (startup does not depend on a system copy of the loader).
- A “Use GPU (Vulkan)” toggle and a “Compute mode” row in diagnostics.

## [2.6.0] — live preview

### Added
- A growing sentence in the HUD (`tiny`/`base-q5_1`, 2 threads, adaptive interval) — preview only;
  text reaches the document after a pause.
- Ready-made profile templates: Slack/Teams/Discord, email, code editor/terminal.
- After a benchmark, the app proposes a lighter model when the current one cannot keep up with
  speech.

## [2.5.0] — background work and context

### Added
- Background AI polish (text is typed immediately, corrected a moment later, cancelled by any key).
- Per-application profiles (format, AI, instruction for the model).
- A self-learning personal dictionary built from typed words.
- A HUD with a preview of the typed text.

## [2.4.0] — foundations

### Added
- The selected Whisper model is loaded in the background (the first dictation does not pay for
  startup).
- Quantized Q5 models with Speed / Balanced / Quality presets.
- Undo of the last dictation (`Ctrl+Alt+Backspace`).
- RTF diagnostics and a 10 s benchmark.
