use chrono::Local;
use std::collections::BTreeMap;

pub fn sample_snippets() -> BTreeMap<String, String> {
    let mut map = BTreeMap::new();
    map.insert(
        "podpis formalny".to_string(),
        "Z poważaniem,\nImię Nazwisko".to_string(),
    );
    map.insert(
        "podpis krótki".to_string(),
        "Pozdrawiam,\nImię".to_string(),
    );
    map.insert(
        "notatka ze spotkania".to_string(),
        "Spotkanie — {data_pl} ({godzina})\n- Ustalenia:\n- Kolejne kroki:\n".to_string(),
    );
    map.insert(
        "wklej link ze schowka".to_string(),
        "Link: {schowek}".to_string(),
    );
    map
}

pub fn normalize_trigger(raw: &str) -> String {
    let mut out = String::with_capacity(raw.len());
    let mut prev_space = true;
    for ch in raw.chars() {
        if ch.is_alphanumeric() {
            for lc in ch.to_lowercase() {
                out.push(lc);
            }
            prev_space = false;
        } else if !prev_space {
            out.push(' ');
            prev_space = true;
        }
    }
    out.trim().to_string()
}

pub fn sanitize_snippets(raw: &BTreeMap<String, String>) -> BTreeMap<String, String> {
    let mut cleaned = BTreeMap::new();
    for (k, v) in raw {
        let key = k.trim();
        if !key.is_empty() && !v.trim().is_empty() {
            cleaned.insert(key.to_string(), v.clone());
        }
    }
    cleaned
}

pub fn expand_template<F>(template: &str, clipboard_reader: F) -> String
where
    F: FnOnce() -> Option<String>,
{
    let now = Local::now();
    let iso_date = now.format("%Y-%m-%d").to_string();
    let pl_date = now.format("%d.%m.%Y").to_string();
    let time_hm = now.format("%H:%M").to_string();
    let year = now.format("%Y").to_string();

    let mut out = template
        .replace("{data}", &iso_date)
        .replace("{date}", &iso_date)
        .replace("{data_pl}", &pl_date)
        .replace("{godzina}", &time_hm)
        .replace("{time}", &time_hm)
        .replace("{rok}", &year)
        .replace("{year}", &year);

    if out.contains("{schowek}") || out.contains("{clipboard}") {
        let clip = clipboard_reader().unwrap_or_default();
        out = out.replace("{schowek}", &clip).replace("{clipboard}", &clip);
    }
    out
}

/// Match an entire spoken phrase against user voice snippets (ignoring case and trailing punctuation).
pub fn apply_voice_snippets<F>(
    text: &str,
    snippets: &BTreeMap<String, String>,
    clipboard_reader: F,
) -> (String, bool)
where
    F: FnOnce() -> Option<String>,
{
    if snippets.is_empty() {
        return (text.to_string(), false);
    }
    let normalized = normalize_trigger(text);
    if normalized.is_empty() {
        return (text.to_string(), false);
    }
    for (trigger, body) in snippets {
        if normalize_trigger(trigger) == normalized {
            return (expand_template(body, clipboard_reader), true);
        }
    }
    (text.to_string(), false)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalizes_and_matches_exact_snippet_only() {
        let mut map = BTreeMap::new();
        map.insert("podpis formalny".to_string(), "Z poważaniem,\nJan".to_string());

        let (expanded, matched) = apply_voice_snippets("Podpis formalny!", &map, || None);
        assert!(matched);
        assert_eq!(expanded, "Z poważaniem,\nJan");

        let (unchanged, matched2) =
            apply_voice_snippets("Dodaj mój podpis formalny tutaj", &map, || None);
        assert!(!matched2);
        assert_eq!(unchanged, "Dodaj mój podpis formalny tutaj");
    }

    #[test]
    fn expands_dynamic_variables_and_clipboard() {
        let out = expand_template("Rok {rok}, link: {schowek}", || {
            Some("https://example.com".to_string())
        });
        assert!(out.contains("https://example.com"));
        assert!(!out.contains("{rok}"));
        assert!(!out.contains("{schowek}"));
    }
}
