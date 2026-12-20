use crate::config::FormatMode;
use std::collections::BTreeMap;

const FILLERS: &[&str] = &["yyy", "yyyy", "eee", "eeee", "hmm", "hmmm", "ymm", "um", "uh", "erm"];

pub struct PostProcessOptions<'a> {
    pub remove_fillers: bool,
    pub smart_chat_punctuation: bool,
    pub format_mode: FormatMode,
    pub app_category: &'a str,
    pub replacements: &'a BTreeMap<String, String>,
}

pub fn postprocess_transcript(raw: &str, opts: &PostProcessOptions<'_>) -> String {
    let mut text = raw.trim().to_string();
    if text.is_empty() {
        return text;
    }

    if opts.remove_fillers {
        text = strip_fillers(&text);
    }

    if !opts.replacements.is_empty() {
        text = apply_replacements(&text, opts.replacements);
    }

    // Collapse duplicate spaces while preserving intentional newlines
    let lines: Vec<String> = text
        .lines()
        .map(|line| {
            let collapsed = line.split_whitespace().collect::<Vec<_>>().join(" ");
            tidy_punctuation_spacing(&collapsed)
        })
        .collect();
    text = lines.join("\n").trim().to_string();

    if opts.smart_chat_punctuation && opts.app_category == "chat" {
        let word_count = text.split_whitespace().count();
        if word_count <= 5 && text.ends_with('.') && !text.ends_with("...") {
            text.pop();
        }
    }

    match opts.format_mode {
        FormatMode::Plain => text,
        FormatMode::Bullets => text
            .lines()
            .filter(|l| !l.trim().is_empty())
            .map(|l| {
                let t = l.trim();
                if t.starts_with("- ") || t.starts_with("* ") {
                    t.to_string()
                } else {
                    format!("- {t}")
                }
            })
            .collect::<Vec<_>>()
            .join("\n"),
        FormatMode::Code => format_code_tokens(&text),
    }
}

fn tidy_punctuation_spacing(line: &str) -> String {
    line.replace(" ,", ",")
        .replace(" .", ".")
        .replace(" ?", "?")
        .replace(" !", "!")
        .replace(" ;", ";")
        .replace(" :", ":")
}

fn format_code_tokens(input: &str) -> String {
    let mut out = input.to_string();
    for (spoken, symbol) in [
        ("otwórz nawias klamrowy", "{"),
        ("zamknij nawias klamrowy", "}"),
        ("otwórz nawias kwadratowy", "["),
        ("zamknij nawias kwadratowy", "]"),
        ("otwórz nawias", "("),
        ("zamknij nawias", ")"),
        ("gruba strzałka", "=>"),
        ("strzałka", "->"),
        ("podkreślenie", "_"),
        ("dwukropek", ":"),
        ("średnik", ";"),
        ("równa się", "="),
    ] {
        out = replace_word_boundary_ci(&out, spoken, symbol);
    }
    out.replace(" ( ", "(")
        .replace(" (", "(")
        .replace("( ", "(")
        .replace(" )", ")")
        .replace(" [", "[")
        .replace("[ ", "[")
        .replace(" ]", "]")
        .replace(" ;", ";")
        .replace(" :", ":")
        .replace(" _ ", "_")
        .trim()
        .to_string()
}

fn strip_fillers(input: &str) -> String {
    let mut out_lines = Vec::new();
    for line in input.lines() {
        let mut kept = Vec::new();
        for token in line.split_whitespace() {
            let core = token
                .trim_matches(|c: char| !c.is_alphanumeric())
                .to_lowercase();
            if FILLERS.contains(&core.as_str()) {
                continue;
            }
            kept.push(token);
        }
        out_lines.push(kept.join(" "));
    }
    out_lines.join("\n")
}

fn apply_replacements(input: &str, replacements: &BTreeMap<String, String>) -> String {
    // Apply longest keys first so multi-word dictionary rules win over single-word rules.
    let mut rules: Vec<(&String, &String)> = replacements.iter().collect();
    rules.sort_by(|a, b| b.0.len().cmp(&a.0.len()));

    let mut result = input.to_string();
    for (src, dst) in rules {
        let s = src.trim();
        if s.is_empty() {
            continue;
        }
        result = replace_word_boundary_ci(&result, s, dst);
    }
    result
}

/// Unicode-safe, case-insensitive word-boundary replacement operating on `char` indices
/// so multi-byte / case-expanding Unicode characters (like `İ` or `ß`) can never panic.
fn replace_word_boundary_ci(text: &str, needle: &str, replacement: &str) -> String {
    let text_chars: Vec<char> = text.chars().collect();
    let needle_lower: Vec<char> = needle.chars().flat_map(|c| c.to_lowercase()).collect();
    if needle_lower.is_empty() || text_chars.is_empty() {
        return text.to_string();
    }

    // Build parallel lowered char sequence + origin char-index map for each lowered char.
    let mut lowered_chars = Vec::with_capacity(text_chars.len());
    let mut origin_idx = Vec::with_capacity(text_chars.len());
    for (orig_i, &ch) in text_chars.iter().enumerate() {
        for lc in ch.to_lowercase() {
            lowered_chars.push(lc);
            origin_idx.push(orig_i);
        }
    }

    let n_len = needle_lower.len();
    let mut out = String::with_capacity(text.len());
    let mut li = 0usize;
    let mut last_orig_emitted = 0usize;

    while li < lowered_chars.len() {
        if li + n_len <= lowered_chars.len() && lowered_chars[li..li + n_len] == needle_lower[..] {
            let start_orig = origin_idx[li];
            let end_orig = origin_idx[li + n_len - 1] + 1;
            let aligned_start = li == 0 || origin_idx[li - 1] != start_orig;
            let aligned_end =
                li + n_len == lowered_chars.len() || origin_idx[li + n_len] != end_orig - 1;
            let left_ok =
                start_orig == 0 || !text_chars[start_orig - 1].is_alphanumeric();
            let right_ok =
                end_orig >= text_chars.len() || !text_chars[end_orig].is_alphanumeric();

            if aligned_start && aligned_end && left_ok && right_ok {
                for &c in &text_chars[last_orig_emitted..start_orig] {
                    out.push(c);
                }
                out.push_str(replacement);
                last_orig_emitted = end_orig;
                li += n_len;
                continue;
            }
        }
        li += 1;
    }

    for &c in &text_chars[last_orig_emitted..] {
        out.push(c);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn removes_fillers_applies_dictionary_and_chat_punctuation() {
        let mut dict = BTreeMap::new();
        dict.insert("voicetyper".to_string(), "VoiceTyper".to_string());
        let opts = PostProcessOptions {
            remove_fillers: true,
            smart_chat_punctuation: true,
            format_mode: FormatMode::Plain,
            app_category: "chat",
            replacements: &dict,
        };
        let out = postprocess_transcript("yyy cześć , voicetyper działa .", &opts);
        assert_eq!(out, "cześć, VoiceTyper działa");
    }

    #[test]
    fn formats_bullet_mode() {
        let dict = BTreeMap::new();
        let opts = PostProcessOptions {
            remove_fillers: false,
            smart_chat_punctuation: false,
            format_mode: FormatMode::Bullets,
            app_category: "document",
            replacements: &dict,
        };
        let out = postprocess_transcript("Pierwszy punkt\nDrugi punkt", &opts);
        assert_eq!(out, "- Pierwszy punkt\n- Drugi punkt");
    }

    #[test]
    fn formats_code_mode_and_handles_expanding_unicode_safely() {
        let mut dict = BTreeMap::new();
        dict.insert("test".to_string(), "TEST".to_string());
        let opts = PostProcessOptions {
            remove_fillers: false,
            smart_chat_punctuation: false,
            format_mode: FormatMode::Code,
            app_category: "code",
            replacements: &dict,
        };
        let out = postprocess_transcript("İstanbul test otwórz nawias x zamknij nawias średnik", &opts);
        assert_eq!(out, "İstanbul TEST(x);");
    }
}
