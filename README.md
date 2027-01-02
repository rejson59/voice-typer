# VoiceTyper

**Native, offline-first voice dictation for Windows 10/11 — written entirely in Rust.**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/rejson59/voice-typer/blob/main/LICENSE)
[![GitHub Release](https://img.shields.io/github/v/release/rejson59/voice-typer)](https://github.com/rejson59/voice-typer/releases/latest)
[![CI: Windows build & tests](https://github.com/rejson59/voice-typer/actions/workflows/build-windows.yml/badge.svg)](https://github.com/rejson59/voice-typer/actions/workflows/build-windows.yml)
[![Rust](https://img.shields.io/badge/language-Rust-orange?logo=rust)](https://www.rust-lang.org/)
[![Downloads](https://img.shields.io/github/downloads/rejson59/voice-typer/total)](https://github.com/rejson59/voice-typer/releases)

VoiceTyper is a lightweight system-tray application that types what you say — live — into any
Windows program. It is a single native Rust executable: no Electron, no WebView2, no Python, no
runtime subscription, and no console window. It is designed to run comfortably on modest hardware
without a GPU.

- **Website & download:** <https://rejson59.github.io/voice-typer/>
- **Latest release:** <https://github.com/rejson59/voice-typer/releases/latest>
- **Update manifest (JSON):** <https://rejson59.github.io/voice-typer/update-manifest.json>

---

## Why VoiceTyper exists

Most dictation tools are either heavy Electron wrappers that consume hundreds of megabytes of RAM,
or cloud services that require a monthly subscription and a permanent internet connection.
VoiceTyper takes a different path:

- **Native Rust, tiny footprint.** A single `VoiceTyper.exe` (~6 MB installer) with no console
  window, no .NET/Python runtime and no background services. It starts fast and stays out of the way.
- **Built for weak hardware.** The local Whisper engine is CPU-friendly (quantized `base-q5_1` /
  `small-q5_1` models), and the UI transparently falls back to a software GPU adapter, so a low-end
  laptop, a headless VM or an RDP session is a first-class target.
- **Local-first, cloud-optional.** Dictate fully offline with an embedded Whisper model, or choose a
  fast cloud engine (Groq, Deepgram, any OpenAI-compatible server) when you want ~1 s responses.
  Nothing is forced on you.
- **Free and open source (MIT).** No accounts, no telemetry, no paywall.

---

## Features

### Dictation engine

- **Live dictation into any application.** Finished sentences are recognised and typed into the
  focused window at natural pauses (pause threshold adjustable from 0.35 to 2.5 s, 0.7 s by
  default), in strict chronological order, without interrupting recording and without waiting for
  you to stop talking.
- **Reliable long dictation.** Long utterances are split on silence windows (no lost first sentences),
  and pasted through the clipboard with the previous clipboard content restored instantly.
- **Global push-to-talk.** A configurable global hotkey (default `F9`), an optional toggle mode, and
  multi-key combinations. `Ctrl+Alt+Backspace` undoes the last dictation (press again to re-insert it
  without AI polish).
- **Live preview HUD.** A focus-free floating bar at the bottom of the monitor shows the growing
  sentence and a live input-level meter. The preview never reaches your document — only the final
  text after a pause is typed.
- **Forced language.** Whisper receives a Polish starting context and a language lock, so background
  noise does not turn your dictation into Danish or English; foreign-language fragments and empty
  results are discarded, and silence is trimmed before transcription.
- **Offline media transcription.** Drag-and-drop WAV, MP3, FLAC, OGG, M4A, AAC or MP4 files and export
  timestamped transcripts to `.txt`, `.md` or `.srt` subtitles — decoded in pure Rust (`hound` +
  `symphonia`, no FFmpeg).

### Speech engines (choose per workflow)

- **Cloud:** Groq Whisper Cloud (`whisper-large-v3-turbo`, ~1 s responses), Deepgram Nova-3, or any
  OpenAI-compatible endpoint.
- **Local server:** `faster-whisper-server`, Speaches or a `whisper.cpp` server over HTTP — GPU on the
  server side, no second runtime in the installer. Auto-detects ports 8000/8001/8080 and probes both
  `/v1/audio/transcriptions` and `/inference`.
- **Local Whisper GGML:** `tiny`, `base`, `base-q5_1`, `small`, `small-q5_1`, `large-v3-turbo-q5`,
  loaded once into memory and kept warm (30 min keep-alive) so the first dictation never waits for a
  model file.
- **GPU via Vulkan:** the installer bundles the Vulkan engine and `vulkan-1.dll`; whisper.cpp uses the
  GPU when a compatible device exists and automatically falls back to the CPU otherwise — one
  installer for every machine.
- **Performance presets & diagnostics.** Speed / Balanced / Quality presets switch engine and model in
  one click; the System tab shows real-time factor (RTF), last STT/AI timings, a rolling average and
  a 10 s benchmark that recommends a lighter model when the current one cannot keep up with speech.

### Writing assistance

- **Typing autocorrect in every app.** Works like a phone keyboard: on each space it restores missing
  Polish diacritics (`slowo` → `słowo`, `dzien` → `dzień`), fixes swapped letters
  (`neiodpowiedniej` → `nieodpowiedniej`) and optionally single-letter typos. 30 000 Polish and
  20 000 English word forms are compiled into the `.exe`, so it works 100 % offline. Password fields,
  terminals and password managers are always skipped, and an ignore list is editable in the UI.
- **AI Polish that does not translate.** The recognised text is typed immediately; an optional AI
  model polishes it in the background (9 s budget). A translated, summarised or refused answer is
  rejected, and rewriting only happens while the cursor is still at the end of the inserted sentence.
- **Voice AI editing (`F10`).** Select text in any app, hold `F10` and say e.g. “shorten to two
  sentences” or “translate to English”. Works with local Ollama, LM Studio / any OpenAI-compatible
  server, or Groq Cloud.
- **Self-learning personal dictionary.** Words you type that no dictionary knows (company names,
  libraries, surnames) are proposed after repeated use; approved words improve speech recognition
  context and are excluded from autocorrect.
- **Per-application profiles.** Each profile carries its own format, AI-polish settings, model
  instruction and up to 12 context terms, matched by window process name (with `*` wildcards).
- **Voice snippets & commands.** Multi-line templates with `{date}`, `{date_pl}`, `{time}`, `{year}`
  and `{clipboard}` variables, plus PL/EN editing commands.

### Platform integration

- **Windows system tray & single instance.** A multi-size `.ico` (16/32/48/256 px) with a live status
  dot, tray menu, silent start in the background, and a Win32 named mutex so a second launch restores
  the existing window instead of opening a duplicate.
- **Custom title bar with native Aero Snap**, dark / light / Windows-system theme that reacts instantly
  (no white flash at startup), and full `PerMonitorV2` DPI scaling (100 / 125 / 150 / 200 %).
- **Reliable storage.** Config and window geometry live in `%LOCALAPPDATA%\VoiceTyper` with atomic
  writes (`*.tmp` → `sync_all` → replace), safe fallback on corrupt JSON, and geometry clamped back to
  a visible monitor after display or DPI changes.
- **Security.** API keys are encrypted with Windows DPAPI, logs are rotated and automatically redact
  secrets, and configuration export/import never contains keys.

### Updates

- **Built-in updater with mandatory SHA-256 verification.** It reads a JSON update manifest or the
  GitHub Releases API, downloads the installer in the background with progress, and cryptographically
  verifies the SHA-256 digest before installing. Stable and beta release channels are wired to real
  pre-release filtering, and a rebuild of the same semantic version is offered when newer.

---

## Installation

### Option A — Download the ready-made installer (recommended)

1. Go to [GitHub Releases](https://github.com/rejson59/voice-typer/releases/latest) and download
   `VoiceTyper-Setup.exe` (or grab it from the
   [project website](https://rejson59.github.io/voice-typer/)).
2. Run the installer. It is a per-user install (no administrator rights required) that adds a Start
   menu entry, optional desktop shortcut, optional autostart and a full uninstaller.
3. Start VoiceTyper. On first run the onboarding asks whether you want the cloud engine (recommended)
   or a fully offline local model, and the tray icon appears.

The installed application checks for updates in the background and verifies every download against
`SHA256SUMS.txt` before installing.

### Option B — Build from source

Requirements: Rust stable (MSVC toolchain via `rustup`), LLVM/CMake for the local `whisper-rs`
engine, and optionally Inno Setup 6 (`ISCC.exe`) to build the installer.

```powershell
# Full release build + tests + PE/VersionInfo/icon/single-instance verification + Inno Setup installer:
.\build.ps1

# Release build and verification without Inno Setup:
.\build.ps1 -SkipInstaller
```

Or with Cargo directly:

```powershell
cargo test --locked          # unit & integration tests
cargo build --release --locked
```

Artifacts:

- `target\release\VoiceTyper.exe` — optimised executable with embedded `.ico`, full `VersionInfo`
  and a `PerMonitorV2` DPI manifest.
- `dist\VoiceTyper-Setup.exe` — per-user Windows installer (Start menu, optional desktop shortcut,
  autostart, full uninstaller).
- `dist\SHA256SUMS.txt` and `dist\update-manifest.json` — cryptographic hashes and update manifest.

To build without the local Whisper engine (cloud/server only), use `.\build.ps1 -NoLocalWhisper`.
To add Vulkan GPU inference, build with the `gpu-vulkan` Cargo feature.

---

## Quick start

| Action | Default shortcut |
|---|---|
| Push-to-talk dictation | `F9` (configurable) |
| Voice AI editing of the selection | `F10` |
| Undo the last dictation | `Ctrl+Alt+Backspace` |

All shortcuts are editable under **System → Global hotkeys**. `Ctrl+Alt+Z` is deliberately not the
default undo shortcut: on the Polish programmer layout `AltGr+Z` types `ż`, and Windows reports
`AltGr` as `Ctrl+Alt`.

The first run offers a choice between the Groq cloud engine (fast, requires a free API key) and a
local offline model (downloaded once). Everything can be changed later under **Speech & AI**.

---

## Architecture overview

VoiceTyper is a single native binary with a small, focused module layout (`src/`):

```
microphone (cpal)
      │
      ▼
audio capture ──► silence/VAD windows ──► STT engine abstraction
                                            │
              ┌─────────────────────────────┼──────────────────────────────┐
              ▼                             ▼                              ▼
   local Whisper GGML              HTTP server (faster-whisper-      cloud (Groq / Deepgram /
   (whisper-rs, CPU/Vulkan)        server / Speaches / whisper.cpp)  OpenAI-compatible)
                                            │
                                            ▼
                              post-processing (punctuation, fillers, spacing)
                                            │
                                            ▼
                              output: Win32 SendInput / clipboard (restored)
                                            │
                                            ▼
                              optional background AI polish (Ollama / OpenAI-compatible / Groq)
```

- **Audio** (`audio.rs`) captures via `cpal`, applies noise gate / gain, and splits speech on silence
  so long dictation stays reliable.
- **Transcription** (`stt.rs`) is an engine abstraction over local GGML models and HTTP endpoints.
- **Output** (`clipboard.rs`, `win_integration.rs`) types Unicode through Win32 `SendInput` and uses
  clipboard pasting only when needed, always restoring the previous clipboard content.
- **UI** (`ui/`, `hud.rs`) is built with `egui`/`eframe`; the floating HUD and tray live outside the
  main window.
- **Single source of truth:** `product.json` drives the product name, AppId, installer GUID,
  version, publisher, data directory, mutex and URLs, and is consumed by `build.rs`, the application
  and `installer/VoiceTyper.iss`.
- **Updates** (`updater.rs`) fetch the manifest or GitHub Releases, download in the background and
  enforce a SHA-256 match before the installer is launched.
- **CI** (`.github/workflows/build-windows.yml`) builds, runs `cargo test`, checks PE subsystem /
  VersionInfo / icon / single-instance behaviour, optionally signs with Authenticode, and publishes
  a tagged release with `SHA256SUMS.txt` and `update-manifest.json`.

---

## Privacy & data

- Local engines process audio entirely on your machine; nothing is uploaded.
- API keys are stored with Windows DPAPI encryption and are redacted from logs.
- Configuration export/import produces JSON without keys, statistics or history.
- There is no telemetry and no account system.

---

## Contributing

Contributions are welcome — bug reports, feature requests, documentation improvements and pull
requests. Please read [CONTRIBUTING.md](CONTRIBUTING.md) for the development setup, how to run the
tests, and the issue/PR workflow.

## License

VoiceTyper is released under the [MIT License](LICENSE).

---

## Migrating from 1.x (Python)

The legacy 1.x line cannot upgrade itself to 2.x: its updater defaults to the beta channel and
expects `.py` files that no longer exist on `main`. To move to the current version:

1. In the old app, set **Release channel → Stable** and click **Check for updates** — it should
   offer a 2.x build.
2. If that fails, download `VoiceTyper-Setup.exe` from the
   [latest release](https://github.com/rejson59/voice-typer/releases/latest) and run the installer.
3. Uninstall the old 1.0.0 (Settings → Apps → VoiceTyper) so the two copies do not compete for `F9`.
   Configuration from 1.x is not migrated.
