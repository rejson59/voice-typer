//! Cheap, lock-free "did the user touch the keyboard since…?" counter.
//!
//! The asynchronous AI correction types the raw transcript immediately and rewrites it once the
//! model answers. Rewriting is only safe while the caret still sits right after our own text, so
//! every real (non-injected) key press bumps this counter; the controller remembers the value at
//! insertion time and refuses to rewrite if it changed in the meantime.

use std::sync::atomic::{AtomicU64, Ordering};

static KEY_SEQ: AtomicU64 = AtomicU64::new(0);

/// Called by the global keyboard hook for every key press that did not come from our own
/// `SendInput` calls (those are flagged as injected and skipped by the hook).
pub fn note_keypress() {
    KEY_SEQ.fetch_add(1, Ordering::Relaxed);
}

/// Monotonic counter of real key presses since the application started.
pub fn keypress_seq() -> u64 {
    KEY_SEQ.load(Ordering::Relaxed)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn counter_only_moves_forward() {
        let before = keypress_seq();
        note_keypress();
        note_keypress();
        assert!(keypress_seq() >= before + 2);
    }
}
