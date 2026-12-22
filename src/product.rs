#![allow(dead_code)]

use std::env;
use std::fs;
use std::path::{Path, PathBuf};

include!(concat!(env!("OUT_DIR"), "/product_meta.rs"));

/// Human readable version, e.g. `2.3.1 (build 113)`. Local developer builds have build `0` and
/// therefore show the bare semantic version.
pub fn version_label() -> String {
    if PRODUCT_BUILD > 0 {
        format!("{PRODUCT_VERSION} (build {PRODUCT_BUILD})")
    } else {
        PRODUCT_VERSION.to_string()
    }
}

/// Embedded 256x256 PNG icon bytes so UI and window icons work regardless of CWD.
pub const EMBEDDED_ICON_PNG: &[u8] = include_bytes!("../assets/voicetyper.png");

/// Embedded multi-size .ico bytes (16x16, 32x32, 48x48, 256x256).
pub const EMBEDDED_ICON_ICO: &[u8] = include_bytes!("../assets/voicetyper.ico");

/// Root user data directory inside `%LOCALAPPDATA%\VoiceTyper` (never beside the .exe).
pub fn data_dir() -> PathBuf {
    #[cfg(windows)]
    {
        if let Ok(local) = env::var("LOCALAPPDATA") {
            let trimmed = local.trim();
            if !trimmed.is_empty() {
                return PathBuf::from(trimmed).join(DATA_DIR_NAME);
            }
        }
        if let Ok(profile) = env::var("USERPROFILE") {
            let trimmed = profile.trim();
            if !trimmed.is_empty() {
                return PathBuf::from(trimmed)
                    .join("AppData")
                    .join("Local")
                    .join(DATA_DIR_NAME);
            }
        }
    }
    #[cfg(not(windows))]
    {
        if let Ok(xdg) = env::var("XDG_DATA_HOME") {
            let trimmed = xdg.trim();
            if !trimmed.is_empty() {
                return PathBuf::from(trimmed).join(DATA_DIR_NAME);
            }
        }
        if let Ok(home) = env::var("HOME") {
            let trimmed = home.trim();
            if !trimmed.is_empty() {
                return PathBuf::from(trimmed)
                    .join(".local")
                    .join("share")
                    .join(DATA_DIR_NAME);
            }
        }
    }
    env::temp_dir().join(DATA_DIR_NAME)
}

pub fn config_path() -> PathBuf {
    data_dir().join("config.json")
}

pub fn logs_dir() -> PathBuf {
    data_dir().join("logs")
}

pub fn log_file_path() -> PathBuf {
    logs_dir().join("voicetyper.log")
}

pub fn models_dir() -> PathBuf {
    data_dir().join("models")
}

pub fn updates_dir() -> PathBuf {
    data_dir().join("updates")
}

pub fn ensure_data_dirs() -> std::io::Result<()> {
    for dir in [data_dir(), logs_dir(), models_dir(), updates_dir()] {
        fs::create_dir_all(&dir)?;
    }
    Ok(())
}

/// Resolve a bundled asset path relative to the executable directory first,
/// independent of the process working directory.
pub fn resolve_resource_path(relative: &str) -> Option<PathBuf> {
    if let Ok(exe) = env::current_exe() {
        if let Some(exe_dir) = exe.parent() {
            let candidate = exe_dir.join(relative);
            if candidate.exists() {
                return Some(candidate);
            }
            if let Some(parent) = exe_dir.parent() {
                let candidate2 = parent.join(relative);
                if candidate2.exists() {
                    return Some(candidate2);
                }
            }
        }
    }
    let fallback = Path::new(relative);
    if fallback.exists() {
        Some(fallback.to_path_buf())
    } else {
        None
    }
}

/// Decode the embedded 256x256 PNG into `egui::IconData` for the window chrome.
pub fn load_embedded_icon_data() -> Option<egui::IconData> {
    let decoder = png::Decoder::new(EMBEDDED_ICON_PNG);
    let mut reader = decoder.read_info().ok()?;
    let mut buf = vec![0u8; reader.output_buffer_size()];
    let info = reader.next_frame(&mut buf).ok()?;
    let bytes = &buf[..info.buffer_size()];
    let rgba = match info.color_type {
        png::ColorType::Rgba => bytes.to_vec(),
        png::ColorType::Rgb => {
            let mut out = Vec::with_capacity((info.width * info.height * 4) as usize);
            for chunk in bytes.chunks_exact(3) {
                out.extend_from_slice(&[chunk[0], chunk[1], chunk[2], 255]);
            }
            out
        }
        _ => return None,
    };
    Some(egui::IconData {
        rgba,
        width: info.width,
        height: info.height,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn embedded_icon_decodes_to_256_rgba() {
        let icon = load_embedded_icon_data().expect("embedded icon should decode");
        assert_eq!(icon.width, 256);
        assert_eq!(icon.height, 256);
        assert_eq!(icon.rgba.len(), 256 * 256 * 4);
    }

    #[test]
    fn product_metadata_constants_are_populated() {
        assert_eq!(PRODUCT_NAME, "VoiceTyper");
        assert!(!APP_ID.is_empty());
        assert!(!PRODUCT_VERSION.is_empty());
        assert!(EXE_NAME.ends_with(".exe"));
        assert!(UPDATE_MANIFEST_URL.starts_with("https://"));
    }
}
