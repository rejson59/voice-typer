use crate::product;
use chrono::Local;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};

const MAX_LOG_BYTES: u64 = 1_500_000;
const MAX_BACKUPS: usize = 3;

static LOGGER: OnceLock<Mutex<FileLogger>> = OnceLock::new();

struct FileLogger {
    path: PathBuf,
    error_count: usize,
}

impl FileLogger {
    fn new(path: PathBuf) -> Self {
        Self {
            path,
            error_count: 0,
        }
    }

    fn rotate_if_needed(&self) {
        let size = match fs::metadata(&self.path) {
            Ok(meta) => meta.len(),
            Err(_) => return,
        };
        if size < MAX_LOG_BYTES {
            return;
        }
        // Shift .2 -> .3, .1 -> .2, current -> .1
        for idx in (1..MAX_BACKUPS).rev() {
            let from = backup_path(&self.path, idx);
            let to = backup_path(&self.path, idx + 1);
            if from.exists() {
                let _ = fs::remove_file(&to);
                let _ = fs::rename(&from, &to);
            }
        }
        let first = backup_path(&self.path, 1);
        let _ = fs::remove_file(&first);
        let _ = fs::rename(&self.path, &first);
    }

    fn write_entry(&mut self, level: &str, context: &str, message: &str) {
        if level == "ERROR" {
            self.error_count = self.error_count.saturating_add(1);
        }
        if let Some(parent) = self.path.parent() {
            let _ = fs::create_dir_all(parent);
        }
        self.rotate_if_needed();
        let timestamp = Local::now().format("%Y-%m-%d %H:%M:%S%.3f");
        let safe_msg = redact_sensitive(message);
        let safe_ctx = redact_sensitive(context);
        let line = format!("[{timestamp}] [{level}] [{safe_ctx}] {safe_msg}\n");
        if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(&self.path) {
            let _ = file.write_all(line.as_bytes());
        }
    }
}

fn backup_path(base: &Path, index: usize) -> PathBuf {
    let name = base
        .file_name()
        .map(|n| n.to_string_lossy().into_owned())
        .unwrap_or_else(|| "voicetyper.log".to_string());
    base.with_file_name(format!("{name}.{index}"))
}

/// Mask API keys, bearer tokens, and long secrets so logs never leak sensitive data.
pub fn redact_sensitive(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    for token in input.split_inclusive(|c: char| c.is_whitespace() || matches!(c, '"' | '\'' | '=' | ':')) {
        let trimmed = token.trim_end_matches(|c: char| c.is_whitespace() || matches!(c, '"' | '\'' | '=' | ':'));
        let suffix = &token[trimmed.len()..];
        let lower = trimmed.to_ascii_lowercase();
        let is_secret = lower.starts_with("gsk_")
            || lower.starts_with("sk-")
            || lower.starts_with("dg_")
            || lower.starts_with("ghp_")
            || lower.starts_with("github_pat_")
            || (trimmed.len() >= 32
                && trimmed.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '-')));
        if is_secret {
            out.push_str("[REDACTED]");
            out.push_str(suffix);
        } else {
            out.push_str(token);
        }
    }
    out
}

pub fn init_logging() -> PathBuf {
    let path = product::log_file_path();
    let _ = LOGGER.set(Mutex::new(FileLogger::new(path.clone())));

    // Capture unexpected panics into the LocalAppData log file safely.
    let prev_hook = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        let loc = info
            .location()
            .map(|l| format!("{}:{}:{}", l.file(), l.line(), l.column()))
            .unwrap_or_else(|| "unknown".to_string());
        let payload = if let Some(s) = info.payload().downcast_ref::<&str>() {
            (*s).to_string()
        } else if let Some(s) = info.payload().downcast_ref::<String>() {
            s.clone()
        } else {
            "panic payload".to_string()
        };
        log_error("panic", &format!("Unhandled panic at {loc}: {payload}"));
        prev_hook(info);
    }));

    log_info(
        "startup",
        &format!("{} {} initialized", product::PRODUCT_NAME, product::PRODUCT_VERSION),
    );
    path
}

pub fn log_info(context: &str, message: &str) {
    if let Some(lock) = LOGGER.get() {
        if let Ok(mut guard) = lock.lock() {
            guard.write_entry("INFO", context, message);
        }
    }
}

pub fn log_warn(context: &str, message: &str) {
    if let Some(lock) = LOGGER.get() {
        if let Ok(mut guard) = lock.lock() {
            guard.write_entry("WARN", context, message);
        }
    }
}

pub fn log_error(context: &str, message: &str) {
    if let Some(lock) = LOGGER.get() {
        if let Ok(mut guard) = lock.lock() {
            guard.write_entry("ERROR", context, message);
        }
    }
}

pub fn session_error_count() -> usize {
    LOGGER
        .get()
        .and_then(|l| l.lock().ok())
        .map(|g| g.error_count)
        .unwrap_or(0)
}

/// Read the last `max_lines` from the active log file for the System settings viewer.
pub fn read_recent_log_lines(max_lines: usize) -> Vec<String> {
    let path = product::log_file_path();
    let Ok(content) = fs::read_to_string(&path) else {
        return Vec::new();
    };
    let lines: Vec<String> = content.lines().map(|l| l.to_string()).collect();
    if lines.len() <= max_lines {
        lines
    } else {
        lines[lines.len() - max_lines..].to_vec()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn redacts_api_keys_without_hiding_normal_messages() {
        let raw = "Authorization failed for key gsk_1234567890abcdef1234567890 in module ai_polish";
        let redacted = redact_sensitive(raw);
        assert!(!redacted.contains("gsk_1234567890"));
        assert!(redacted.contains("[REDACTED]"));
        assert!(redacted.contains("ai_polish"));
    }

    #[test]
    fn logger_writes_and_rotates_safely() {
        let tmp = std::env::temp_dir().join(format!("vt_log_test_{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(&tmp).unwrap();
        let log_path = tmp.join("test.log");
        let mut logger = FileLogger::new(log_path.clone());
        logger.write_entry("INFO", "unit_test", "hello world");
        logger.write_entry("ERROR", "unit_test", "secret sk-test-secret-12345");
        let text = fs::read_to_string(&log_path).unwrap();
        assert!(text.contains("[INFO] [unit_test] hello world"));
        assert!(text.contains("[ERROR] [unit_test] secret [REDACTED]"));
        assert_eq!(logger.error_count, 1);
        let _ = fs::remove_dir_all(&tmp);
    }
}
