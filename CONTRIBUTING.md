# Contributing to VoiceTyper

Thanks for your interest in improving VoiceTyper! This document explains how to set up a
development environment, run the tests, and submit issues and pull requests.

## Project status

VoiceTyper is a native Windows desktop application written in Rust. The codebase targets
**Windows 10/11 (x64)**; the UI, tray integration, hotkeys and audio pipeline are Windows-specific,
so a Windows machine (or a Windows CI runner) is required for most work.

## Development setup

### Prerequisites

1. **Rust stable** — install via [rustup](https://rustup.rs/). The MSVC toolchain is used on
   Windows (`stable-x86_64-pc-windows-msvc`).
2. **LLVM / libclang** — required by `whisper-rs` (bindgen) for the local Whisper engine.
   On Windows, install [LLVM](https://releases.llvm.org/) and set:

   ```powershell
   $env:LIBCLANG_PATH = "C:\Program Files\LLVM\bin"
   ```

3. **CMake** — used to build the bundled `whisper.cpp` (usually installed with the Visual Studio
   “Desktop development with C++” workload).
4. **Optional: Inno Setup 6** — only needed to build the installer (`ISCC.exe`).
5. **Optional: Vulkan SDK** — only needed for the `gpu-vulkan` feature.

### Build & run

```powershell
# Build the release binary (uses the committed Cargo.lock)
cargo build --release --locked

# Or use the project build script, which also verifies PE metadata, icon,
# single-instance mutex, config/log locations and builds the installer:
.\build.ps1
```

The build script reads all product metadata from `product.json` (single source of truth). Keep
`Cargo.toml` and `product.json` versions in sync — CI verifies this.

### Running the tests

```powershell
cargo test --locked
```

The suite contains unit and integration tests across the audio, autocorrect, STT, updater, hotkey
and media-transcription modules. The crate is built with `#![deny(warnings)]`, so a warning fails
the build in CI — please keep it warning-free.

### Linting

```powershell
cargo clippy --all-targets --locked
```

Clippy runs in CI in advisory mode while the backlog is cleared; new code should be clean.

## How to report a bug

1. Check the [existing issues](https://github.com/rejson59/voice-typer/issues) first.
2. Open a new issue using the **Bug report** template.
3. Include the exact version/build (see the System tab → **Copy diagnostics**), Windows version,
   steps to reproduce, expected vs actual behaviour, and the relevant lines from
   `%LOCALAPPDATA%\VoiceTyper\logs\voicetyper.log`.

## How to request a feature

Open a new issue using the **Feature request** template and describe the problem you want solved,
not just the solution. Mention whether it can work fully offline.

## Pull requests

1. Fork the repository and create a topic branch from `main`.
2. Keep changes focused; one concern per PR.
3. Add or update tests for behaviour you change. Make sure `cargo test --locked` passes.
4. Follow the existing style (`cargo fmt`, descriptive names, English comments and commit messages).
5. Use [Conventional Commits](https://www.conventionalcommits.org/) (the repository uses
   `feat:`, `fix:`, `chore:`, `docs:`).
6. Do not commit secrets, model weights, or build artifacts (`target/` and `dist/` are git-ignored).
7. Open the PR against `main` and fill in the pull request template.

### Release & dependency policy

- `Cargo.lock` is committed and builds use `--locked`; dependency bumps go through Dependabot PRs.
- Major bumps of `egui`, `eframe`, `whisper-rs` and `whisper-rs-sys` are intentionally excluded from
  automation because they need manual audio/UI testing.

## Code of conduct

Be respectful and constructive. Assume good intent, stay on topic, and keep discussions technical.
Harassment or personal attacks are not acceptable.

## License

By contributing, you agree that your contributions are licensed under the
[MIT License](LICENSE).
