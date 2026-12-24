//! System-wide typing autocorrect: restores missing Polish diacritics and fixes swapped letters
//! while the user types in ANY Windows application (Notepad, browsers, chat apps, IDEs…).
//!
//! The correction engine is pure Rust and unit-tested; it is driven by the existing low-level
//! keyboard hook in [`crate::hotkeys`], which forwards every non-injected key event here.
//!
//! Design constraints:
//! - Corrections must never fight legitimate words, so a typed word is only replaced when it is
//!   unknown, the candidate is a reasonably frequent dictionary word and the choice is unambiguous.
//! - Password fields, terminals and password managers are never touched.
//! - Injected keystrokes (dictation, clipboard paste, the correction itself) are ignored by the
//!   hook before they reach this module, so autocorrect can never recurse.
//! - The hook runs on a dedicated thread; every correction is O(word length) and finishes in
//!   well under a millisecond so Windows never drops the hook.

use crate::config::AutocorrectMode;
use std::collections::{HashMap, HashSet};
use std::sync::{Mutex, OnceLock};
use std::time::{Duration, Instant};

/// Frequency-ordered Polish words (30 000 most common forms).
const PL_DICT: &str = include_str!("../assets/dict/pl.txt");
/// Frequency-ordered English words (20 000 most common forms).
const EN_DICT: &str = include_str!("../assets/dict/en.txt");

const MAX_WORD_CHARS: usize = 24;

/// Rank limit (0 = most frequent) above which a diacritic fix is considered too rare.
const DIACRITICS_RANK_LIMIT: u32 = 30_000;
/// Rank limit for swapped-letter fixes.
const TRANSPOSITION_RANK_LIMIT: u32 = 15_000;
/// Rank limit for missing/extra/wrong letter fixes in [`AutocorrectMode::Smart`].
const SMART_RANK_LIMIT: u32 = 6_000;
/// A candidate must be at least this much more likely than the runner-up.
const AMBIGUITY_FACTOR: u32 = 4;
/// A word that exists in the corpus may still be a misspelling: restore diacritics only when the
/// accented spelling is at least this much more frequent ("dzien" -> "dzień", but never "mama").
const RESCUE_FACTOR: u32 = 12;

const ALPHABET: &[char] = &[
    'a', 'ą', 'b', 'c', 'ć', 'd', 'e', 'ę', 'f', 'g', 'h', 'i', 'j', 'k', 'l', 'ł', 'm', 'n', 'ń',
    'o', 'ó', 'p', 'q', 'r', 's', 'ś', 't', 'u', 'v', 'w', 'x', 'y', 'z', 'ź', 'ż',
];

/// Productive Polish prefixes so valid inflected/prefixed words ("nieodpowiedniej", "największy")
/// are recognised even when the exact form is missing from the frequency list.
const PREFIXES: &[&str] = &[
    "nie", "naj", "prze", "przed", "przy", "pod", "nad", "roz", "bez", "współ", "wspol", "wielo",
    "pół", "pol", "auto", "anty", "super", "mikro", "makro", "ultra", "tele", "foto", "eko", "bio",
    "geo", "termo", "kontr", "pseudo", "arcy", "samo", "do", "za", "na", "po", "wy", "od", "ob",
    "w", "z",
];

/// Processes in which autocorrect must stay completely passive (terminals reinterpret Backspace,
/// password managers would leak typed secrets to a dictionary).
const BLOCKED_PROCESSES: &[&str] = &[
    "cmd.exe",
    "conhost.exe",
    "windowsterminal.exe",
    "wt.exe",
    "powershell.exe",
    "pwsh.exe",
    "mintty.exe",
    "putty.exe",
    "alacritty.exe",
    "wezterm-gui.exe",
    "conemu.exe",
    "conemu64.exe",
    "hyper.exe",
    "kitty.exe",
    "keepass.exe",
    "keepassxc.exe",
    "1password.exe",
    "bitwarden.exe",
    "dashlane.exe",
    "lastpass.exe",
    "enpass.exe",
    "roboform.exe",
    "keepass2.exe",
    // Elevated tools: UIPI discards our injected replacement, so never swallow their keystrokes.
    "taskmgr.exe",
    "regedit.exe",
    "mmc.exe",
    "msiexec.exe",
    "consent.exe",
    "winlogon.exe",
    "logonui.exe",
    "lockapp.exe",
    "services.exe",
    "lsass.exe",
    "csrss.exe",
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CorrectionKind {
    Diacritics,
    Transposition,
    Letter,
}

impl CorrectionKind {
    pub fn label(self) -> &'static str {
        match self {
            Self::Diacritics => "polskie znaki",
            Self::Transposition => "przestawione litery",
            Self::Letter => "literówka",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Correction {
    pub original: String,
    pub fixed: String,
    pub kind: CorrectionKind,
}

// ---------------------------------------------------------------------------------------------
// Frequency dictionaries
// ---------------------------------------------------------------------------------------------

struct Dict {
    ranks: HashMap<&'static str, u32>,
}

impl Dict {
    fn parse(text: &'static str) -> Self {
        let mut ranks = HashMap::with_capacity(32 * 1024);
        for (idx, line) in text.lines().enumerate() {
            let word = line.trim();
            if !word.is_empty() {
                ranks.entry(word).or_insert(idx as u32);
            }
        }
        Self { ranks }
    }

    fn rank(&self, word: &str) -> Option<u32> {
        self.ranks.get(word).copied()
    }
}

static PL: OnceLock<Dict> = OnceLock::new();
static EN: OnceLock<Dict> = OnceLock::new();

fn pl() -> &'static Dict {
    PL.get_or_init(|| Dict::parse(PL_DICT))
}

fn en() -> &'static Dict {
    EN.get_or_init(|| Dict::parse(EN_DICT))
}

/// Parse both dictionaries ahead of the first keystroke so the very first correction is instant.
pub fn preload() {
    let _ = pl().ranks.len();
    let _ = en().ranks.len();
}

/// Frequency rank of a known word (`None` = unknown). A small prefix penalty keeps exact hits
/// preferred over decomposed prefixed forms.
fn known_rank(word: &str) -> Option<u32> {
    known_rank_inner(word, 0)
}

fn known_rank_inner(word: &str, depth: u8) -> Option<u32> {
    let chars = word.chars().count();
    if chars < 2 {
        return None;
    }
    if let Some(rank) = pl().rank(word) {
        return Some(rank);
    }
    if let Some(rank) = en().rank(word) {
        return Some(rank);
    }
    if depth >= 2 {
        return None;
    }
    for prefix in PREFIXES {
        if word.starts_with(prefix) && chars >= prefix.chars().count() + 3 {
            let rest = &word[prefix.len()..];
            if let Some(rank) = known_rank_inner(rest, depth + 1) {
                if chars >= 5 {
                    return Some(rank.saturating_add(1500));
                }
                return Some(rank);
            }
        }
    }
    None
}

// ---------------------------------------------------------------------------------------------
// Candidate generation
// ---------------------------------------------------------------------------------------------

fn diacritic_alternatives(c: char) -> &'static [char] {
    match c {
        'a' => &['ą'],
        'c' => &['ć'],
        'e' => &['ę'],
        'l' => &['ł'],
        'n' => &['ń'],
        'o' => &['ó'],
        's' => &['ś'],
        'z' => &['ź', 'ż'],
        _ => &[],
    }
}

/// All spellings that only differ by diacritics (at least one added), capped for long words.
fn diacritic_variants(word: &str) -> Vec<String> {
    let chars: Vec<char> = word.chars().collect();
    let mut variants = Vec::new();
    let mut current = String::with_capacity(word.len() + 4);
    build_diacritics(&chars, 0, &mut current, &mut variants, false);
    variants
}

fn build_diacritics(
    chars: &[char],
    idx: usize,
    current: &mut String,
    out: &mut Vec<String>,
    changed: bool,
) {
    if out.len() >= 256 {
        return;
    }
    if idx == chars.len() {
        if changed {
            out.push(current.clone());
        }
        return;
    }
    let len_before = current.len();
    current.push(chars[idx]);
    build_diacritics(chars, idx + 1, current, out, changed);
    current.truncate(len_before);
    for alt in diacritic_alternatives(chars[idx]) {
        current.push(*alt);
        build_diacritics(chars, idx + 1, current, out, true);
        current.truncate(len_before);
    }
}

fn transposition_variants(word: &str) -> Vec<String> {
    let chars: Vec<char> = word.chars().collect();
    let mut out = Vec::new();
    for i in 0..chars.len().saturating_sub(1) {
        if chars[i] == chars[i + 1] {
            continue;
        }
        let mut cand = chars.clone();
        cand.swap(i, i + 1);
        out.push(cand.into_iter().collect());
    }
    out
}

fn deletion_variants(word: &str) -> Vec<String> {
    let chars: Vec<char> = word.chars().collect();
    if chars.len() <= 6 {
        return Vec::new();
    }
    let mut out = Vec::new();
    for i in 0..chars.len() {
        let mut cand = chars.clone();
        cand.remove(i);
        out.push(cand.into_iter().collect());
    }
    out
}

fn substitution_variants(word: &str) -> Vec<String> {
    let chars: Vec<char> = word.chars().collect();
    let mut out = Vec::new();
    for i in 0..chars.len() {
        for alt in ALPHABET {
            if *alt == chars[i] {
                continue;
            }
            let mut cand = chars.clone();
            cand[i] = *alt;
            out.push(cand.into_iter().collect());
        }
    }
    out
}

fn insertion_variants(word: &str) -> Vec<String> {
    let chars: Vec<char> = word.chars().collect();
    let mut out = Vec::new();
    for i in 0..=chars.len() {
        for alt in ALPHABET {
            let mut cand = chars.clone();
            cand.insert(i, *alt);
            out.push(cand.into_iter().collect());
        }
    }
    out
}

// ---------------------------------------------------------------------------------------------
// Correction decision
// ---------------------------------------------------------------------------------------------

fn restore_case(original: &str, fixed_lower: &str) -> String {
    let all_upper = original.chars().all(|c| c.is_uppercase());
    if all_upper && original.chars().count() > 1 {
        return fixed_lower.to_uppercase();
    }
    let mut out = String::with_capacity(fixed_lower.len());
    let mut iter = fixed_lower.chars();
    if let Some(first) = iter.next() {
        if original.chars().next().map(|c| c.is_uppercase()).unwrap_or(false) {
            out.extend(first.to_uppercase());
        } else {
            out.push(first);
        }
        out.push_str(iter.as_str());
    }
    out
}

fn is_ignored(word: &str, ignored: &HashSet<String>) -> bool {
    !ignored.is_empty() && ignored.contains(&word.to_lowercase())
}

/// Core decision function. `word` is the exact text typed by the user (case preserved).
pub fn find_correction(
    word: &str,
    mode: AutocorrectMode,
    ignored: &HashSet<String>,
) -> Option<Correction> {
    if mode == AutocorrectMode::Off {
        return None;
    }
    let chars_len = word.chars().count();
    if chars_len < 3 || chars_len > MAX_WORD_CHARS {
        return None;
    }
    if !word.chars().all(|c| c.is_alphabetic()) {
        return None;
    }
    let rest_lower = word.chars().skip(1).all(|c| !c.is_uppercase());
    let all_upper = word.chars().all(|c| c.is_uppercase());
    // Mixed case such as "iPhone" / "WiFi" is intentional and never corrected.
    if !rest_lower && !all_upper {
        return None;
    }
    let lower = word.to_lowercase();
    if is_ignored(&lower, ignored) {
        return None;
    }
    if let Some(typed_rank) = known_rank(&lower) {
        return diacritic_rescue(word, &lower, typed_rank, ignored);
    }

    let mut best: Option<(String, u32, CorrectionKind)> = None;

    let mut consider = |candidate: String, kind: CorrectionKind, limit: u32| {
        if candidate == lower || is_ignored(&candidate, ignored) {
            return;
        }
        let Some(rank) = known_rank(&candidate) else {
            return;
        };
        if rank > limit {
            return;
        }
        let better = match &best {
            None => true,
            Some((best_word, best_rank, _)) => {
                candidate != *best_word && (rank, &candidate) < (*best_rank, best_word)
            }
        };
        if better {
            best = Some((candidate, rank, kind));
        }
    };

    // 1. Missing diacritics ("slowo" -> "słowo") — safest and most useful fix.
    let diacritics_limit = DIACRITICS_RANK_LIMIT;
    for variant in diacritic_variants(&lower) {
        consider(variant, CorrectionKind::Diacritics, diacritics_limit);
    }

    // 2. Swapped adjacent letters ("neiodpowiedniej" -> "nieodpowiedniej").
    if mode >= AutocorrectMode::Standard && chars_len >= 5 {
        let limit = if chars_len >= 7 {
            TRANSPOSITION_RANK_LIMIT
        } else {
            TRANSPOSITION_RANK_LIMIT / 3
        };
        for variant in transposition_variants(&lower) {
            consider(variant, CorrectionKind::Transposition, limit);
        }
    }

    // 3. Missing / extra / wrong single letter — aggressive, opt-in only.
    if mode >= AutocorrectMode::Smart {
        if chars_len >= 6 {
            for variant in deletion_variants(&lower) {
                consider(variant, CorrectionKind::Letter, SMART_RANK_LIMIT);
            }
        }
        if chars_len >= 6 && chars_len <= 13 {
            for variant in substitution_variants(&lower) {
                consider(variant, CorrectionKind::Letter, SMART_RANK_LIMIT);
            }
        }
        if chars_len >= 6 && chars_len <= 10 {
            for variant in insertion_variants(&lower) {
                consider(variant, CorrectionKind::Letter, SMART_RANK_LIMIT);
            }
        }
    }

    let (fixed_lower, best_rank, kind) = best?;

    // Reject ambiguous results: any competing word of similar likelihood means guessing.
    let mut rivals = 0u32;
    let mut check = |candidate: &str, limit: u32| {
        if rivals > 0 || candidate == fixed_lower {
            return;
        }
        if let Some(rank) = known_rank(candidate) {
            if rank <= limit && rank.saturating_mul(AMBIGUITY_FACTOR) >= best_rank {
                rivals += 1;
            }
        }
    };
    for variant in diacritic_variants(&lower) {
        check(&variant, DIACRITICS_RANK_LIMIT);
    }
    if mode >= AutocorrectMode::Standard && chars_len >= 5 {
        for variant in transposition_variants(&lower) {
            check(&variant, TRANSPOSITION_RANK_LIMIT);
        }
    }
    if mode >= AutocorrectMode::Smart && chars_len >= 6 {
        for variant in deletion_variants(&lower) {
            check(&variant, SMART_RANK_LIMIT);
        }
    }
    if rivals > 0 {
        return None;
    }

    if is_ignored(&fixed_lower, ignored) {
        return None;
    }
    let fixed = restore_case(word, &fixed_lower);
    if fixed == word {
        return None;
    }
    Some(Correction {
        original: word.to_string(),
        fixed,
        kind,
    })
}

/// Restore diacritics on a word that the frequency corpus already contains in its unaccented
/// (misspelled) form, e.g. „dzien” → „dzień”, „prosze” → „proszę”.
///
/// The accented spelling must be much more frequent, so genuine words such as „mama” (330) are
/// never turned into „mamą” (1550) just because the corpus also lists them.
fn diacritic_rescue(
    word: &str,
    lower: &str,
    typed_rank: u32,
    ignored: &HashSet<String>,
) -> Option<Correction> {
    let limit = typed_rank / RESCUE_FACTOR;
    if limit == 0 {
        return None;
    }
    let mut best: Option<(String, u32)> = None;
    for variant in diacritic_variants(lower) {
        if is_ignored(&variant, ignored) {
            continue;
        }
        let Some(rank) = known_rank(&variant) else {
            continue;
        };
        if rank > limit {
            continue;
        }
        let better = match &best {
            None => true,
            Some((best_word, best_rank)) => (rank, &variant) < (*best_rank, best_word),
        };
        if better {
            best = Some((variant, rank));
        }
    }
    let (fixed_lower, best_rank) = best?;

    let mut rivals = 0u32;
    for variant in diacritic_variants(lower) {
        if rivals > 0 || variant == fixed_lower {
            continue;
        }
        if let Some(rank) = known_rank(&variant) {
            if rank <= limit && rank.saturating_mul(AMBIGUITY_FACTOR) >= best_rank {
                rivals += 1;
            }
        }
    }
    if rivals > 0 {
        return None;
    }

    let fixed = restore_case(word, &fixed_lower);
    if fixed == word {
        return None;
    }
    Some(Correction {
        original: word.to_string(),
        fixed,
        kind: CorrectionKind::Diacritics,
    })
}

// ---------------------------------------------------------------------------------------------
// Self-learning personal dictionary
// ---------------------------------------------------------------------------------------------

/// A word the user keeps typing that neither frequency dictionary knows („Kubernetes”, „Rejson”,
/// „webhook”). After a few sightings it is offered as a personal dictionary entry, which then
/// feeds the recogniser's initial prompt and is never "corrected" by autocorrect.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LearnedCandidate {
    pub word: String,
    pub count: u32,
}

struct Learning {
    /// lowercase word -> (sightings, first spelling seen)
    counts: HashMap<String, (u32, String)>,
    dismissed: HashSet<String>,
    accepted: HashSet<String>,
}

const LEARN_MAX_ENTRIES: usize = 512;

/// How long the most recent injection is "warm" for learning corrections made in documents.
const INJECTION_WINDOW_SECS: u64 = 30;
/// Corrections of our own inserted text are tiny: allow edits of at most this many characters
/// (insert / delete / replace) to classify a typed word as a correction of our text.
const CORRECTION_EDIT_DISTANCE: usize = 2;

/// Words of the most recent injection (dictation / AI polish / AI edit), stored for the
/// learning-from-corrections fast path. Rebuilt every injection, so it never grows.
static RECENT_INJECTION: OnceLock<Mutex<Option<(Instant, HashSet<String>)>>> = OnceLock::new();

/// Splits inserted text into lowercased word parts for the correction fast path.
fn parse_injected_words(text: &str) -> HashSet<String> {
    text.split_whitespace()
        .map(|w| w.trim_matches(|c: char| !c.is_alphabetic()).to_lowercase())
        .filter(|w| !w.is_empty())
        .collect()
}

/// Called by the controller every time the app inserts text into a document (dictation,
/// AI polish in the background, AI edit, undo of a dictation).
pub fn note_injection(text: &str) {
    let words = parse_injected_words(text);
    if words.is_empty() {
        return;
    }
    if let Ok(mut guard) = RECENT_INJECTION
        .get_or_init(|| Mutex::new(None))
        .lock()
    {
        *guard = Some((Instant::now(), words));
    }
}

/// Bounded Levenshtein distance: returns true when `a` and `b` can be made equal with at most
/// `CORRECTION_EDIT_DISTANCE` insert/delete/replace operations. Both words are short
/// (at most two dozen characters), so a full DP is fine.
fn edit_distance_at_most_two(a: &str, b: &str) -> bool {
    let a: Vec<char> = a.chars().collect();
    let b: Vec<char> = b.chars().collect();
    let (la, lb) = (a.len(), b.len());
    if la.abs_diff(lb) > CORRECTION_EDIT_DISTANCE {
        return false;
    }
    let mut prev: Vec<usize> = (0..=lb).collect();
    for i in 1..=la {
        let mut curr = vec![0usize; lb + 1];
        curr[0] = i;
        for j in 1..=lb {
            let cost = usize::from(a[i - 1] != b[j - 1]);
            curr[j] = (curr[j - 1] + 1).min(prev[j] + 1).min(prev[j - 1] + cost);
        }
        prev = curr;
    }
    prev[lb] <= CORRECTION_EDIT_DISTANCE
}

/// Is the typed word a correction of our own inserted text? A correction must be:
/// - typed within [`INJECTION_WINDOW_SECS`] after the last injection,
/// - NOT part of the inserted text (otherwise it is just the user re-reading/typing our words),
/// - a near-match (at most 2 edits) of some inserted word — that is how the user fixes our text
///   without re-typing the whole sentence.
fn is_correction_of_injection(key: &str) -> bool {
    let guard = match RECENT_INJECTION.get_or_init(|| Mutex::new(None)).lock() {
        Ok(g) => g,
        Err(_) => return false,
    };
    let Some((at, words)) = guard.as_ref() else {
        return false;
    };
    if at.elapsed() > Duration::from_secs(INJECTION_WINDOW_SECS) {
        return false;
    }
    if words.contains(&key.to_lowercase()) {
        return false;
    }
    words.iter().any(|w| edit_distance_at_most_two(&key.to_lowercase(), w))
}

static LEARNING: OnceLock<Mutex<Learning>> = OnceLock::new();

fn learning() -> &'static Mutex<Learning> {
    LEARNING.get_or_init(|| {
        Mutex::new(Learning {
            counts: HashMap::new(),
            dismissed: HashSet::new(),
            accepted: HashSet::new(),
        })
    })
}

/// Is this something a personal dictionary should contain? Rejects code fragments, numbers,
/// URLs and very short/long tokens so the list stays useful.
fn is_learnable_word(word: &str) -> bool {
    let chars = word.chars().count();
    if !(4..=24).contains(&chars) {
        return false;
    }
    if !word.chars().all(|c| c.is_alphabetic()) {
        return false;
    }
    if word.chars().any(|c| c.is_numeric()) {
        return false;
    }
    let lower = word.to_lowercase();
    let has_vowel = lower
        .chars()
        .any(|c| matches!(c, 'a' | 'e' | 'i' | 'o' | 'u' | 'y' | 'ą' | 'ę' | 'ó'));
    if !has_vowel {
        return false;
    }
    known_rank(&lower).is_none()
}

/// Called for every finished word the user typed by hand (cheap, lock is held briefly).
pub fn observe_typed_word(raw: &str) {
    let word = raw.trim_matches(|c: char| !c.is_alphabetic());
    if !is_learnable_word(word) {
        return;
    }
    let key = word.to_lowercase();
    let correction = is_correction_of_injection(&key);
    let Ok(mut guard) = learning().lock() else {
        return;
    };
    if guard.accepted.contains(&key) || guard.dismissed.contains(&key) {
        return;
    }
    if !guard.counts.contains_key(&key) && guard.counts.len() >= LEARN_MAX_ENTRIES {
        return;
    }
    let entry = guard.counts.entry(key).or_insert_with(|| (0, word.to_string()));
    entry.0 = entry.0.saturating_add(1);
    if correction && entry.0 < 3 {
        // A correction made in a document over our own text is a deliberate signal — offer it
        // right away instead of waiting for three independent sightings.
        entry.0 = 3;
    }
}

/// Words the user accepted — they are never offered again.
pub fn update_personal_words(accepted: &[String]) {
    if let Ok(mut guard) = learning().lock() {
        guard.accepted = accepted
            .iter()
            .map(|w| w.trim().to_lowercase())
            .filter(|w| !w.is_empty())
            .collect();
        // A word that just became part of the dictionary disappears from the suggestions.
        let accepted = guard.accepted.clone();
        guard.counts.retain(|key, _| !accepted.contains(key));
    }
}

/// Most frequently typed unknown words, ready to be offered to the user.
pub fn learned_candidates(min_count: u32, limit: usize) -> Vec<LearnedCandidate> {
    let Ok(guard) = learning().lock() else {
        return Vec::new();
    };
    let mut out: Vec<LearnedCandidate> = guard
        .counts
        .values()
        .filter(|(count, _)| *count >= min_count)
        .map(|(count, word)| LearnedCandidate {
            word: word.clone(),
            count: *count,
        })
        .collect();
    out.sort_by(|a, b| b.count.cmp(&a.count).then_with(|| a.word.cmp(&b.word)));
    out.truncate(limit);
    out
}

/// „Nie proponuj więcej tego słowa”.
pub fn dismiss_learned_word(word: &str) {
    let key = word.trim().to_lowercase();
    if key.is_empty() {
        return;
    }
    if let Ok(mut guard) = learning().lock() {
        guard.counts.remove(&key);
        guard.dismissed.insert(key);
    }
}

/// Number of words waiting for a decision (used for the badge in the sidebar).
pub fn pending_learned_count(min_count: u32) -> usize {
    learning()
        .lock()
        .map(|guard| guard.counts.values().filter(|(c, _)| *c >= min_count).count())
        .unwrap_or(0)
}

// ---------------------------------------------------------------------------------------------
// Runtime settings & notices shared with the UI thread
// ---------------------------------------------------------------------------------------------

struct Settings {
    mode: AutocorrectMode,
    ignored: HashSet<String>,
    active: bool,
}

static SETTINGS: OnceLock<Mutex<Settings>> = OnceLock::new();
static NOTICE: OnceLock<Mutex<Option<(std::time::Instant, String)>>> = OnceLock::new();

fn settings() -> &'static Mutex<Settings> {
    SETTINGS.get_or_init(|| {
        Mutex::new(Settings {
            mode: AutocorrectMode::default(),
            ignored: HashSet::new(),
            active: true,
        })
    })
}

fn notice_slot() -> &'static Mutex<Option<(std::time::Instant, String)>> {
    NOTICE.get_or_init(|| Mutex::new(None))
}

/// Called by the controller whenever the configuration changes.
pub fn update_settings(mode: AutocorrectMode, ignored: &[String]) {
    if let Ok(mut guard) = settings().lock() {
        guard.mode = mode;
        guard.ignored = ignored.iter().map(|w| w.to_lowercase()).collect();
        guard.active = mode != AutocorrectMode::Off;
    }
}

fn is_active() -> bool {
    settings().lock().map(|g| g.active).unwrap_or(false)
}

/// Correct a word using the live configuration.
pub fn correct_word(word: &str) -> Option<Correction> {
    if word.is_empty() {
        return None;
    }
    let (mode, ignored) = {
        let guard = settings().lock().ok()?;
        (guard.mode, guard.ignored.clone())
    };
    if mode == AutocorrectMode::Off {
        return None;
    }
    find_correction(word, mode, &ignored)
}

fn push_notice(text: String) {
    if let Ok(mut guard) = notice_slot().lock() {
        *guard = Some((std::time::Instant::now(), text));
    }
}

/// Latest autocorrection summary for the floating HUD ("slowo” → „słowo”), consumed once.
pub fn take_notice() -> Option<String> {
    let mut guard = notice_slot().lock().ok()?;
    let (at, text) = guard.take()?;
    if at.elapsed() > std::time::Duration::from_secs(6) {
        return None;
    }
    Some(text)
}

pub fn sanitize_ignore_words(raw: &[String]) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for item in raw {
        for piece in item.split([',', ';', '\n', '\t']) {
            let word = piece.trim().to_lowercase();
            if word.chars().count() < 2 || word.chars().count() > MAX_WORD_CHARS {
                continue;
            }
            if !word.chars().all(|c| c.is_alphabetic()) {
                continue;
            }
            if !out.contains(&word) {
                out.push(word);
            }
            if out.len() >= 200 {
                return out;
            }
        }
    }
    out
}

// ---------------------------------------------------------------------------------------------
// Windows keyboard glue
// ---------------------------------------------------------------------------------------------

#[cfg(windows)]
mod hook {
    use super::*;
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::sync::MutexGuard;
    use windows_sys::Win32::UI::Input::KeyboardAndMouse::{GetKeyboardLayout, ToUnicodeEx};
    use windows_sys::Win32::UI::WindowsAndMessaging::{
        GetForegroundWindow, GetGUIThreadInfo, GetWindowLongW, GetWindowThreadProcessId,
        GUITHREADINFO, GWL_STYLE,
    };

    /// `ES_PASSWORD` edit-control style (the autocorrect must stay away from password fields).
    const ES_PASSWORD_STYLE: i32 = 0x0000_0020;

    const VK_BACK: u32 = 0x08;
    const VK_TAB: u32 = 0x09;
    const VK_RETURN: u32 = 0x0D;
    const VK_SHIFT: u32 = 0x10;
    const VK_CONTROL: u32 = 0x11;
    const VK_MENU: u32 = 0x12;
    const VK_CAPITAL: u32 = 0x14;
    const VK_ESCAPE: u32 = 0x1B;
    const VK_SPACE: u32 = 0x20;
    const VK_PRIOR: u32 = 0x21;
    const VK_NEXT: u32 = 0x22;
    const VK_END: u32 = 0x23;
    const VK_HOME: u32 = 0x24;
    const VK_LEFT: u32 = 0x25;
    const VK_UP: u32 = 0x26;
    const VK_RIGHT: u32 = 0x27;
    const VK_DOWN: u32 = 0x28;
    const VK_DELETE: u32 = 0x2E;
    const VK_LSHIFT: u32 = 0xA0;
    const VK_RSHIFT: u32 = 0xA1;
    const VK_LCONTROL: u32 = 0xA2;
    const VK_RCONTROL: u32 = 0xA3;
    const VK_LMENU: u32 = 0xA4;
    const VK_RMENU: u32 = 0xA5;
    const VK_LWIN: u32 = 0x5B;
    const VK_RWIN: u32 = 0x5C;

    static READY: AtomicBool = AtomicBool::new(false);

    struct Typing {
        word: String,
        shift: bool,
        ctrl: bool,
        alt: bool,
        caps: bool,
        foreground: isize,
    }

    static TYPING: OnceLock<Mutex<Typing>> = OnceLock::new();

    fn typing() -> &'static Mutex<Typing> {
        TYPING.get_or_init(|| {
            Mutex::new(Typing {
                word: String::new(),
                shift: false,
                ctrl: false,
                alt: false,
                caps: false,
                foreground: 0,
            })
        })
    }

    fn guard() -> Option<MutexGuard<'static, Typing>> {
        typing().lock().ok()
    }

    fn current_foreground() -> isize {
        unsafe { GetForegroundWindow() as isize }
    }

    fn update_modifier(state: &mut Typing, vk: u32, down: bool) {
        match vk {
            VK_SHIFT | VK_LSHIFT | VK_RSHIFT => state.shift = down,
            VK_CONTROL | VK_LCONTROL | VK_RCONTROL => state.ctrl = down,
            VK_MENU | VK_LMENU | VK_RMENU => state.alt = down,
            VK_CAPITAL => {
                if down {
                    state.caps = !state.caps;
                }
            }
            _ => {}
        }
    }

    /// AltGr arrives as Ctrl+Alt and must still produce text.
    fn alt_gr(state: &Typing) -> bool {
        state.ctrl && state.alt
    }

    unsafe fn decode_char(state: &Typing, vk: u32, scan: u32) -> Option<char> {
        let mut keys = [0u8; 256];
        if state.shift {
            keys[VK_SHIFT as usize] = 0x80;
        }
        if state.ctrl {
            keys[VK_CONTROL as usize] = 0x80;
        }
        if state.alt {
            keys[VK_MENU as usize] = 0x80;
        }
        if state.caps {
            keys[VK_CAPITAL as usize] = 0x01;
        }
        let fg = GetForegroundWindow();
        let thread_id = if fg.is_null() {
            0
        } else {
            let mut pid = 0u32;
            GetWindowThreadProcessId(fg, &mut pid)
        };
        let layout = GetKeyboardLayout(thread_id);
        let mut buf = [0u16; 8];
        let written = ToUnicodeEx(
            vk,
            scan,
            keys.as_ptr(),
            buf.as_mut_ptr(),
            buf.len() as i32,
            0,
            layout,
        );
        if written <= 0 {
            return None;
        }
        char::from_u32(u32::from(buf[0]))
    }

    fn is_password_field() -> bool {
        unsafe {
            let fg = GetForegroundWindow();
            if fg.is_null() {
                return false;
            }
            let mut pid = 0u32;
            let tid = GetWindowThreadProcessId(fg, &mut pid);
            if tid == 0 {
                return false;
            }
            let mut info: GUITHREADINFO = std::mem::zeroed();
            info.cbSize = std::mem::size_of::<GUITHREADINFO>() as u32;
            if GetGUIThreadInfo(tid, &mut info) == 0 {
                return false;
            }
            if info.hwndFocus.is_null() {
                return false;
            }
            let style = GetWindowLongW(info.hwndFocus, GWL_STYLE);
            style & ES_PASSWORD_STYLE != 0
        }
    }

    fn foreground_pid() -> u32 {
        unsafe {
            let fg = GetForegroundWindow();
            if fg.is_null() {
                return 0;
            }
            let mut pid = 0u32;
            GetWindowThreadProcessId(fg, &mut pid);
            pid
        }
    }

    fn process_allows_correction() -> bool {
        // Never rewrite what the user types inside VoiceTyper's own windows (settings, snippets…).
        if foreground_pid() == std::process::id() {
            return false;
        }
        let (process, _title) = crate::win_integration::active_foreground_app();
        let lower = process.to_ascii_lowercase();
        if !lower.is_empty() && BLOCKED_PROCESSES.contains(&lower.as_str()) {
            return false;
        }
        !is_password_field()
    }

    fn is_word_char(ch: char) -> bool {
        ch.is_alphabetic()
    }

    fn is_boundary(ch: char) -> bool {
        matches!(
            ch,
            ' ' | '\r' | '\n' | '.' | ',' | ';' | ':' | '!' | '?' | ')' | ']' | '}' | '"' | '\''
                | '»' | '”' | '…' | '/'
        )
    }

    /// Evaluate the buffered word and, when a confident fix exists, replace it in the target app.
    /// Returns `true` when the boundary key must be swallowed (its character is re-injected).
    fn evaluate(boundary: Option<char>) -> bool {
        let (word, foreground) = match guard() {
            Some(mut state) => {
                let word = std::mem::take(&mut state.word);
                (word, state.foreground)
            }
            None => return false,
        };
        if word.chars().count() < 3 || word.chars().count() > MAX_WORD_CHARS {
            return false;
        }
        if foreground == 0 || foreground != current_foreground() {
            return false;
        }
        // Learn before deciding whether to correct: unknown words are exactly the ones we keep.
        observe_typed_word(&word);
        let Some(correction) = correct_word(&word) else {
            return false;
        };
        if !process_allows_correction() {
            return false;
        }

        crate::logging::log_info(
            "autocorrect",
            &format!(
                "{} -> {} ({})",
                correction.original,
                correction.fixed,
                correction.kind.label()
            ),
        );
        push_notice(format!(
            "Autokorekta: „{}” → „{}”",
            correction.original, correction.fixed
        ));

        crate::clipboard::send_backspaces(word.chars().count());
        crate::clipboard::type_text_unicode(&correction.fixed);
        match boundary {
            Some('\r') => crate::clipboard::press_enter(),
            Some(ch) => {
                let mut buf = [0u8; 4];
                crate::clipboard::type_text_unicode(ch.encode_utf8(&mut buf));
            }
            None => {}
        }
        true
    }

    /// Entry point used by the low-level keyboard hook.
    ///
    /// Returns `true` when the key event must be swallowed (the correction re-injects it).
    pub fn handle_key_event(vk: u32, scan: u32, down: bool, injected: bool) -> bool {
        if injected {
            return false;
        }
        if !READY.swap(true, Ordering::Relaxed) {
            preload();
            let _ = crate::logging::log_info("autocorrect", "Typing autocorrect hook armed");
        }

        let Some(mut state) = guard() else {
            return false;
        };
        update_modifier(&mut state, vk, down);
        if !down {
            return false;
        }
        // Pure modifier presses (Shift/Ctrl/Alt/CapsLock/Win) are not text.
        if matches!(
            vk,
            VK_SHIFT
                | VK_LSHIFT
                | VK_RSHIFT
                | VK_CONTROL
                | VK_LCONTROL
                | VK_RCONTROL
                | VK_MENU
                | VK_LMENU
                | VK_RMENU
                | VK_CAPITAL
                | VK_LWIN
                | VK_RWIN
        ) {
            return false;
        }
        if !is_active() {
            state.word.clear();
            return false;
        }
        // Real shortcuts (Ctrl/Alt/Win) never produce dictionary text; AltGr does.
        if (state.ctrl || state.alt) && !alt_gr(&state) {
            state.word.clear();
            return false;
        }

        match vk {
            VK_BACK => {
                state.word.pop();
                return false;
            }
            VK_ESCAPE
            | VK_TAB
            | VK_LEFT
            | VK_RIGHT
            | VK_UP
            | VK_DOWN
            | VK_HOME
            | VK_END
            | VK_DELETE
            | VK_PRIOR
            | VK_NEXT => {
                state.word.clear();
                return false;
            }
            VK_SPACE => {
                drop(state);
                return evaluate(Some(' '));
            }
            VK_RETURN => {
                drop(state);
                return evaluate(Some('\r'));
            }
            _ => {}
        }

        let decoded = unsafe { decode_char(&state, vk, scan) };
        match decoded {
            Some(ch) if is_word_char(ch) => {
                if state.word.chars().count() >= MAX_WORD_CHARS {
                    state.word.clear();
                }
                if state.word.is_empty() {
                    state.foreground = current_foreground();
                }
                state.word.push(ch);
                false
            }
            Some(ch) if is_boundary(ch) => {
                drop(state);
                evaluate(Some(ch))
            }
            _ => {
                state.word.clear();
                false
            }
        }
    }
}

#[cfg(windows)]
pub use hook::handle_key_event;

#[cfg(test)]
mod tests {
    use super::*;

    fn no_ignored() -> HashSet<String> {
        HashSet::new()
    }

    #[test]
    fn learns_only_useful_unknown_words() {
        // Known Polish words are never suggested.
        assert!(!is_learnable_word("słowo"));
        assert!(!is_learnable_word("nie"));
        // Too short / too long / code-like tokens are rejected.
        assert!(!is_learnable_word("ok"));
        assert!(!is_learnable_word(&"a".repeat(30)));
        assert!(!is_learnable_word("foo_bar"));
        assert!(!is_learnable_word("abc123"));
        assert!(!is_learnable_word("bcdf"));
        // Real jargon the dictionaries do not know is accepted.
        assert!(is_learnable_word("Kubernetes"));
        assert!(is_learnable_word("rejson"));
    }

    #[test]
    fn candidates_need_repeated_sightings_and_can_be_dismissed() {
        dismiss_learned_word("zzzzzqq");
        for _ in 0..3 {
            observe_typed_word("zzzzzqq");
        }
        assert!(learned_candidates(3, 10)
            .iter()
            .all(|c| c.word != "zzzzzqq"));

        // Punctuation around the word must not matter, and the counter must cross the threshold.
        for _ in 0..3 {
            observe_typed_word("Kubernetes,");
        }
        assert!(is_learnable_word("Kubernetes"));
        let found = learned_candidates(3, 50)
            .into_iter()
            .find(|c| c.word.eq_ignore_ascii_case("kubernetes"));
        assert!(found.is_some(), "repeated unknown words must be offered");
        assert!(pending_learned_count(3) >= 1);

        // Accepting it removes it from the list for good.
        update_personal_words(&["Kubernetes".to_string()]);
        assert!(learned_candidates(3, 50)
            .iter()
            .all(|c| !c.word.eq_ignore_ascii_case("kubernetes")));
        update_personal_words(&[]);
    }

    #[test]
    fn corrections_of_our_own_injection_are_offered_immediately() {
        // Injected text and a one-character correction typed right after it:
        // the word is unknown to the dictionaries, differs from the injection by one edit
        // and must jump straight to the offer threshold (3) instead of waiting for 3× sightings.
        note_injection("krakow jest wielka sado");
        observe_typed_word("krakows");
        let found = learned_candidates(3, 50)
            .into_iter()
            .find(|c| c.word == "krakows");
        assert!(found.is_some(), "correction of our own injection must be offered right away");

        // A word that IS part of the injection is not a correction — it keeps the normal
        // 3-occurrence path and must not appear after a single sighting. Uses a fresh word
        // so no other test can have bumped its count first.
        note_injection("vectorium xxx");
        observe_typed_word("vectorium");
        assert!(learned_candidates(3, 50).iter().all(|c| c.word != "vectorium"));

        // A word that is neither in the injection nor near-edit of anything inside it must
        // stay on the normal path too.
        note_injection("vectorium xxx");
        observe_typed_word("zenoxle");
        assert!(learned_candidates(3, 50).iter().all(|c| c.word != "zenoxle"));
    }

    #[test]
    fn edit_distance_is_bounded_and_exact() {
        assert!(edit_distance_at_most_two("krakows", "krakow"));
        assert!(edit_distance_at_most_two("krakow", "krakows"));
        assert!(edit_distance_at_most_two("kubernetes", "kubernetes"));
        assert!(edit_distance_at_most_two("abc", "ab"));
        // Length difference over the bound cannot match.
        assert!(!edit_distance_at_most_two("abc", "abcdef"));
        // 3+ edits cannot match.
        assert!(!edit_distance_at_most_two("abcxyz", "xyzabc"));
        assert!(!edit_distance_at_most_two("krakowski", "krakow"));
        assert!(edit_distance_at_most_two("krakowski", "krakowska"));
    }

    #[test]
    fn dictionaries_are_loaded_and_ordered_by_frequency() {
        assert!(pl().rank("nie").unwrap() < pl().rank("kwiecień").unwrap_or(u32::MAX));
        assert!(known_rank("słowo").is_some());
        assert!(known_rank("nieodpowiedniej").is_some()); // via "nie" + "odpowiedniej"
        assert!(known_rank("zzzzqqq").is_none());
    }

    #[test]
    fn restores_missing_polish_diacritics() {
        let c = find_correction("slowo", AutocorrectMode::Diacritics, &no_ignored()).unwrap();
        assert_eq!(c.fixed, "słowo");
        assert_eq!(c.kind, CorrectionKind::Diacritics);

        let c = find_correction("lodz", AutocorrectMode::Diacritics, &no_ignored()).unwrap();
        assert_eq!(c.fixed, "łódź");

        let c = find_correction("Lodz", AutocorrectMode::Diacritics, &no_ignored()).unwrap();
        assert_eq!(c.fixed, "Łódź");
    }

    #[test]
    fn restores_diacritics_on_corpus_misspellings_but_not_real_words() {
        // "dzien" and "prosze" exist in the frequency corpus as subtitle misspellings.
        let c = find_correction("dzien", AutocorrectMode::Diacritics, &no_ignored()).unwrap();
        assert_eq!(c.fixed, "dzień");
        let c = find_correction("prosze", AutocorrectMode::Diacritics, &no_ignored()).unwrap();
        assert_eq!(c.fixed, "proszę");
        // Both spellings are legitimate words of similar frequency — never guess.
        assert!(find_correction("mama", AutocorrectMode::Smart, &no_ignored()).is_none());
        assert!(find_correction("pisze", AutocorrectMode::Smart, &no_ignored()).is_none());
        assert!(find_correction("kat", AutocorrectMode::Smart, &no_ignored()).is_none());
        assert!(find_correction("sad", AutocorrectMode::Smart, &no_ignored()).is_none());
    }

    #[test]
    fn does_not_touch_valid_words_or_short_words() {
        assert!(find_correction("słowo", AutocorrectMode::Smart, &no_ignored()).is_none());
        assert!(find_correction("kot", AutocorrectMode::Smart, &no_ignored()).is_none());
        assert!(find_correction("to", AutocorrectMode::Smart, &no_ignored()).is_none());
        assert!(find_correction("iPhone", AutocorrectMode::Smart, &no_ignored()).is_none());
    }

    #[test]
    fn fixes_common_swapped_letter_typos() {
        let c = find_correction("przeprsazam", AutocorrectMode::Standard, &no_ignored())
            .expect("transposition fix");
        assert_eq!(c.fixed, "przepraszam");
        let c = find_correction("neiodpowiedniej", AutocorrectMode::Standard, &no_ignored())
            .expect("transposition fix");
        assert_eq!(c.fixed, "nieodpowiedniej");
    }

    #[test]
    fn fixes_swapped_letters_in_standard_mode() {
        let c = find_correction("neiodpowiedniej", AutocorrectMode::Standard, &no_ignored())
            .expect("transposition fix");
        assert_eq!(c.fixed, "nieodpowiedniej");
        assert_eq!(c.kind, CorrectionKind::Transposition);
        assert!(
            find_correction("neiodpowiedniej", AutocorrectMode::Diacritics, &no_ignored())
                .is_none()
        );
    }

    #[test]
    fn respects_ignore_list() {
        // Ignoring the replacement suppresses the fix…
        let ignored: HashSet<String> = ["nieodpowiedniej".to_string()].into_iter().collect();
        assert!(find_correction("neiodpowiedniej", AutocorrectMode::Standard, &ignored).is_none());
        // …and so does ignoring the word the user actually typed.
        let ignored: HashSet<String> = ["neiodpowiedniej".to_string()].into_iter().collect();
        assert!(find_correction("neiodpowiedniej", AutocorrectMode::Standard, &ignored).is_none());
        // Diacritic rescue obeys the list as well.
        let ignored: HashSet<String> = ["dzień".to_string()].into_iter().collect();
        assert!(find_correction("dzien", AutocorrectMode::Diacritics, &ignored).is_none());
        assert!(find_correction("dzien", AutocorrectMode::Diacritics, &no_ignored()).is_some());
    }

    #[test]
    fn off_mode_never_corrects() {
        assert!(find_correction("slowo", AutocorrectMode::Off, &no_ignored()).is_none());
    }

    #[test]
    fn sanitizes_ignore_words_from_loose_input() {
        let raw = vec![" Warszawa ".to_string(), "foo, bar;baz".to_string(), "x".to_string()];
        assert_eq!(
            sanitize_ignore_words(&raw),
            vec!["warszawa".to_string(), "foo".to_string(), "bar".to_string(), "baz".to_string()]
        );
    }
}
