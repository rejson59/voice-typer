#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CommandResult {
    pub text: String,
    pub delete_words: usize,
    pub delete_sentence: bool,
    pub press_enter: bool,
}

fn strip_trailing_punct(s: &str) -> &str {
    s.trim().trim_end_matches(['.', '!', '?', ',', ';', ':'])
}

/// Apply Polish & English spoken editing commands.
pub fn parse_voice_commands(
    raw: &str,
    enabled: bool,
    allow_send_command: bool,
) -> CommandResult {
    let trimmed = raw.trim();
    if !enabled || trimmed.is_empty() {
        return CommandResult {
            text: trimmed.to_string(),
            delete_words: 0,
            delete_sentence: false,
            press_enter: false,
        };
    }

    let lowered = strip_trailing_punct(trimmed).to_lowercase();

    // Standalone deletion commands
    if matches!(
        lowered.as_str(),
        "usuń ostatnie słowo"
            | "usun ostatnie slowo"
            | "skasuj ostatnie słowo"
            | "delete last word"
            | "scratch that word"
    ) {
        return CommandResult {
            text: String::new(),
            delete_words: 1,
            delete_sentence: false,
            press_enter: false,
        };
    }

    if matches!(
        lowered.as_str(),
        "usuń ostatnie zdanie"
            | "usun ostatnie zdanie"
            | "skasuj ostatnie zdanie"
            | "delete last sentence"
            | "scratch that"
    ) {
        return CommandResult {
            text: String::new(),
            delete_words: 0,
            delete_sentence: true,
            press_enter: false,
        };
    }

    let mut text = trimmed.to_string();
    let mut press_enter = false;

    // Optional send message command (opt-in only for safety)
    if allow_send_command {
        for phrase in [
            "wyślij wiadomość",
            "wyslij wiadomosc",
            "send message",
        ] {
            let clean_end = strip_trailing_punct(&text).to_lowercase();
            if clean_end == phrase {
                return CommandResult {
                    text: String::new(),
                    delete_words: 0,
                    delete_sentence: false,
                    press_enter: true,
                };
            }
            if clean_end.ends_with(&format!(" {phrase}")) {
                let cut_chars = phrase.chars().count();
                let mut chars: Vec<char> = strip_trailing_punct(&text).chars().collect();
                if chars.len() > cut_chars {
                    chars.truncate(chars.len() - cut_chars);
                    text = chars.into_iter().collect::<String>().trim().to_string();
                    press_enter = true;
                }
            }
        }
    }

    // Inline paragraph & newline substitutions
    for (phrase, repl) in [
        ("nowy akapit", "\n\n"),
        ("new paragraph", "\n\n"),
        ("nowa linia", "\n"),
        ("new line", "\n"),
    ] {
        text = replace_phrase_case_insensitive(&text, phrase, repl);
    }

    // Clean stray spaces around newlines
    while text.contains(" \n") {
        text = text.replace(" \n", "\n");
    }
    while text.contains("\n ") {
        text = text.replace("\n ", "\n");
    }

    CommandResult {
        text: text.trim().to_string(),
        delete_words: 0,
        delete_sentence: false,
        press_enter,
    }
}

fn replace_phrase_case_insensitive(text: &str, phrase: &str, replacement: &str) -> String {
    let lower = text.to_lowercase();
    let p_lower = phrase.to_lowercase();
    if !lower.contains(&p_lower) {
        return text.to_string();
    }
    // Simple word-boundary replacement operating on UTF-8 char indices safely
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    let bytes = lower.as_bytes();
    let orig_bytes = text.as_bytes();
    let p_len = p_lower.len();

    while i < bytes.len() {
        if i + p_len <= bytes.len() && &lower[i..i + p_len] == p_lower {
            let left_ok = i == 0
                || !text[..i]
                    .chars()
                    .next_back()
                    .map(|c| c.is_alphanumeric())
                    .unwrap_or(false);
            let right_ok = i + p_len == bytes.len()
                || !text[i + p_len..]
                    .chars()
                    .next()
                    .map(|c| c.is_alphanumeric())
                    .unwrap_or(false);
            if left_ok && right_ok {
                out.push_str(replacement);
                i += p_len;
                // Skip optional trailing punctuation right after command phrase
                if i < orig_bytes.len() && matches!(orig_bytes[i], b'.' | b',' | b'!') {
                    i += 1;
                }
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
    fn standalone_delete_and_newlines_work() {
        let r1 = parse_voice_commands("Usuń ostatnie słowo.", true, false);
        assert_eq!(r1.delete_words, 1);
        assert!(r1.text.is_empty());

        let r2 = parse_voice_commands("Pierwszy wiersz nowa linia drugi wiersz", true, false);
        assert_eq!(r2.text, "Pierwszy wiersz\ndrugi wiersz");

        let r3 = parse_voice_commands("Cześć wyślij wiadomość", true, false);
        assert!(!r3.press_enter);

        let r4 = parse_voice_commands("Cześć wyślij wiadomość", true, true);
        assert!(r4.press_enter);
        assert_eq!(r4.text, "Cześć");
    }
}
