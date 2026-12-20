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
        .map(|line| line.split_whitespace().collect::<Vec<_>>().join(" "))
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
        FormatMode::Code => text
            .replace(" otwórz nawias ", "(")
            .replace(" zamknij nawias ", ")")
            .replace(" dwukropek ", ":")
            .replace(" średnik ", ";")
            .trim()
            .to_string(),
    }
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

fn replace_word_boundary_ci(text: &str, needle: &str, replacement: &str) -> String {
    let lower = text.to_lowercase();
    let n_lower = needle.to_lowercase();
    if !lower.contains(&n_lower) {
        return text.to_string();
    }
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    let n_len = n_lower.len();
    while i < lower.len() {
        if i + n_len <= lower.len()
            && lower.is_char_boundary(i)
            && lower.is_char_boundary(i + n_len)
            && &lower[i..i + n_len] == n_lower
        {
            let left_ok = i == 0
                || !text[..i]
                    .chars()
                    .next_back()
                    .map(|c| c.is_alphanumeric())
                    .unwrap_or(false);
            let right_ok = i + n_len == lower.len()
                || !text[i + n_len..]
                    .chars()
                    .next()
                    .map(|c| c.is_alphanumeric())
                    .unwrap_or(false);
            if left_ok && right_ok {
                out.push_str(replacement);
                i += n_len;
                continue;
            }
        }
        if let Some(ch) = text[i..].chars().next() {
            out.push(ch);
            i += ch.len_utf8();
        } else {
            break;
        }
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
        let out = postprocess_transcript("yyy cześć, voicetyper działa.", &opts);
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
}
