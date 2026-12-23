use crate::logging;
use crate::product;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::fs::{self, File};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::Duration;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct UpdateManifest {
    pub version: String,
    /// CI build number (`v2.3.1-build.112` → 112). Lets two builds of the *same* semantic
    /// version be distinguished, which is exactly how this project publishes rebuilds.
    #[serde(default)]
    pub build: u64,
    pub download_url: String,
    pub sha256: String,
    #[serde(default)]
    pub notes: String,
    #[serde(default)]
    pub published_at: String,
    #[serde(default)]
    pub size_bytes: u64,
}

impl UpdateManifest {
    /// `2.3.1 (build 112)` — used in banners, tooltips and the sidebar.
    pub fn version_label(&self) -> String {
        if self.build > 0 {
            format!("{} (build {})", self.version, self.build)
        } else {
            self.version.clone()
        }
    }
}

#[derive(Debug, Clone)]
pub enum UpdateCheckOutcome {
    UpToDate { latest: String },
    UpdateAvailable(UpdateManifest),
}

/// Which releases the updater is allowed to offer.
///
/// `Stable` (default) ignores GitHub pre-releases — the same rule the legacy 1.x "Testowe"
/// channel tripped over. `Preview` opts in to pre-releases explicitly.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReleaseChannel {
    Stable,
    Preview,
}

impl ReleaseChannel {
    pub fn parse(raw: &str) -> Self {
        if raw.trim().eq_ignore_ascii_case("preview") {
            ReleaseChannel::Preview
        } else {
            ReleaseChannel::Stable
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            ReleaseChannel::Stable => "stable",
            ReleaseChannel::Preview => "preview",
        }
    }

    pub fn label_pl(self) -> &'static str {
        match self {
            ReleaseChannel::Stable => "Stabilne",
            ReleaseChannel::Preview => "Testowe (pre-release)",
        }
    }

    pub fn allows_prerelease(self) -> bool {
        self == ReleaseChannel::Preview
    }
}

pub fn parse_semver(raw: &str) -> Option<(u64, u64, u64)> {
    let cleaned = raw
        .trim()
        .trim_start_matches(['v', 'V'])
        .split(['-', '+'])
        .next()
        .unwrap_or("");
    let parts: Vec<&str> = cleaned.split('.').collect();
    if parts.is_empty() || parts.len() > 4 {
        return None;
    }
    let major = parts.first()?.parse::<u64>().ok()?;
    let minor = parts.get(1).and_then(|s| s.parse::<u64>().ok()).unwrap_or(0);
    let patch = parts.get(2).and_then(|s| s.parse::<u64>().ok()).unwrap_or(0);
    Some((major, minor, patch))
}

pub fn is_newer_version(current: &str, candidate: &str) -> bool {
    match (parse_semver(current), parse_semver(candidate)) {
        (Some(cur), Some(cand)) => cand > cur,
        _ => false,
    }
}

/// Extract the `build.N` counter from a release tag such as `v2.3.1-build.112`.
pub fn parse_build_number(raw: &str) -> u64 {
    let lower = raw.to_ascii_lowercase();
    for marker in ["build.", "build-", "build_", "build "] {
        if let Some(idx) = lower.find(marker) {
            let digits: String = lower[idx + marker.len()..]
                .chars()
                .take_while(|c| c.is_ascii_digit())
                .collect();
            if let Ok(n) = digits.parse::<u64>() {
                return n;
            }
        }
    }
    // Legacy scheme without the word "build": `voicetyper-windows-85`.
    if let Some((_, tail)) = lower.rsplit_once('-') {
        if !tail.is_empty() && tail.chars().all(|c| c.is_ascii_digit()) {
            if let Ok(n) = tail.parse::<u64>() {
                return n;
            }
        }
    }
    0
}

/// Should the user be offered `manifest`?
///
/// True when the semantic version is newer, or — for the same version — when CI published a newer
/// build. Builds are only compared when both sides know their number (a local developer build has
/// build `0`), so an unknown counter never triggers a phantom update.
pub fn is_update_available(current_version: &str, current_build: u64, manifest: &UpdateManifest) -> bool {
    if is_newer_version(current_version, &manifest.version) {
        return true;
    }
    match (parse_semver(current_version), parse_semver(&manifest.version)) {
        (Some(cur), Some(cand)) if cur == cand => {
            manifest.build > 0 && current_build > 0 && manifest.build > current_build
        }
        _ => false,
    }
}

pub fn validate_https_url(url: &str) -> Result<String, String> {
    let trimmed = url.trim();
    if !trimmed.starts_with("https://") {
        return Err("Źródło aktualizacji musi używać bezpiecznego protokołu HTTPS.".to_string());
    }
    let host = extract_host(trimmed)
        .ok_or_else(|| "Nieprawidłowy adres URL źródła aktualizacji.".to_string())?;
    if host.contains('@') || host.is_empty() {
        return Err("Nieprawidłowy host w adresie aktualizacji.".to_string());
    }
    Ok(trimmed.to_string())
}

fn extract_host(url: &str) -> Option<String> {
    let rest = url.strip_prefix("https://")?;
    let authority = rest.split('/').next()?;
    let host = authority.split(':').next()?;
    if host.is_empty() {
        None
    } else {
        Some(host.to_ascii_lowercase())
    }
}

pub fn is_valid_sha256_hex(s: &str) -> bool {
    let t = s.trim();
    t.len() == 64 && t.bytes().all(|b| b.is_ascii_hexdigit())
}

/// Check for updates using either a configured JSON manifest URL or GitHub Releases API.
pub fn check_for_updates(
    source_url: &str,
    current_version: &str,
    current_build: u64,
    channel: ReleaseChannel,
) -> Result<UpdateCheckOutcome, String> {
    let effective_url = if source_url.trim().is_empty() {
        product::UPDATE_MANIFEST_URL
    } else {
        source_url.trim()
    };
    let validated = validate_https_url(effective_url)?;
    // GitHub Pages serves static files with a 10-minute CDN cache; a release published seconds
    // ago would stay invisible. A unique query string makes every check a cache miss, so a new
    // build shows up immediately instead of "you already have the newest version".
    let request_url = if validated.contains('?') {
        validated.clone()
    } else {
        let stamp = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0);
        format!("{validated}?vy={stamp}")
    };

    let agent = ureq::AgentBuilder::new()
        .timeout(Duration::from_secs(12))
        .build();

    let resp = agent
        .get(&request_url)
        .set("Accept", "application/json, application/vnd.github+json")
        .set(
            "User-Agent",
            &format!("{}/{}", product::PRODUCT_NAME, product::PRODUCT_VERSION),
        )
        .call()
        .map_err(map_update_http_error)?;

    let payload: Value = resp
        .into_json()
        .map_err(|e| format!("Nieprawidłowy format JSON manifestu aktualizacji: {e}"))?;

    let manifest = if payload.get("download_url").is_some() && payload.get("sha256").is_some() {
        parse_direct_manifest(&payload)?
    } else if let Some(releases) = payload.as_array() {
        // GitHub `/releases` list endpoint — what the legacy 1.x updater used as its default
        // source. Pick the newest stable release instead of failing on the array payload.
        let best = pick_best_release(releases, channel).ok_or_else(|| {
            if channel.allows_prerelease() {
                "Wydania GitHub nie zawierają żadnej wersji do zainstalowania.".to_string()
            } else {
                "Wydania GitHub nie zawierają żadnej stabilnej wersji do zainstalowania \
                 (kanał „Stabilne” pomija wersje testowe)."
                    .to_string()
            }
        })?;
        parse_github_release(best, &agent)?
    } else if payload.get("tag_name").is_some() && payload.get("assets").is_some() {
        parse_github_release(&payload, &agent)?
    } else {
        return Err("Źródło aktualizacji nie zawiera rozpoznawalnego manifestu JSON ani wydania GitHub.".to_string());
    };

    logging::log_info(
        "updater",
        &format!(
            "Sprawdzono aktualizacje: obecna {} (build {}), dostępna {} (build {})",
            current_version, current_build, manifest.version, manifest.build
        ),
    );

    if is_update_available(current_version, current_build, &manifest) {
        Ok(UpdateCheckOutcome::UpdateAvailable(manifest))
    } else {
        Ok(UpdateCheckOutcome::UpToDate {
            latest: manifest.version,
        })
    }
}

fn parse_direct_manifest(payload: &Value) -> Result<UpdateManifest, String> {
    let m: UpdateManifest = serde_json::from_value(payload.clone())
        .map_err(|e| format!("Uszkodzony manifest aktualizacji: {e}"))?;
    validate_https_url(&m.download_url)?;
    if !is_valid_sha256_hex(&m.sha256) {
        return Err(
            "Manifest aktualizacji nie zawiera prawidłowej 64-znakowej sumy kontrolnej SHA-256."
                .to_string(),
        );
    }
    Ok(m)
}

/// Semantic version and CI build number of one release object (list item or single release).
///
/// Tags come in two shapes: `v2.3.2-build.114` (current) and `voicetyper-windows-85` (the legacy
/// 1.x line), where the version has to be recovered from the release *name*.
fn release_version_and_build(release: &Value) -> Option<((u64, u64, u64), u64)> {
    let tag = release
        .get("tag_name")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim();
    let name = release
        .get("name")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim();
    let version_text = if parse_semver(tag).is_some() {
        tag.trim_start_matches(['v', 'V']).to_string()
    } else {
        name.split_whitespace()
            .find(|tok| parse_semver(tok).is_some())
            .map(|tok| tok.trim_start_matches(['v', 'V']).to_string())
            .unwrap_or_else(|| tag.to_string())
    };
    let build = parse_build_number(tag).max(parse_build_number(name));
    // A release without any SemVer (pure legacy tags such as `voicetyper-windows-85` whose name
    // lost the version) still ranks below every versioned release instead of aborting the check.
    let version = parse_semver(&version_text).unwrap_or((0, 0, 0));
    if version == (0, 0, 0) && build == 0 {
        return None;
    }
    Some((version, build))
}

/// Pick the newest stable release out of a GitHub `/releases` **list** response.
///
/// Drafts are always skipped. Pre-releases only count on the `preview` channel, so a client can
/// never be pushed onto a test build by accident, and the legacy `voicetyper-windows-NN` line is
/// ranked by its parsed version/build.
fn pick_best_release(releases: &[Value], channel: ReleaseChannel) -> Option<&Value> {
    let mut best: Option<(&Value, (u64, u64, u64), u64)> = None;
    for release in releases {
        if release
            .get("draft")
            .and_then(|v| v.as_bool())
            .unwrap_or(false)
        {
            continue;
        }
        if !channel.allows_prerelease()
            && release
                .get("prerelease")
                .and_then(|v| v.as_bool())
                .unwrap_or(false)
        {
            continue;
        }
        let Some((version, build)) = release_version_and_build(release) else {
            continue;
        };
        let better = match best {
            None => true,
            Some((_, best_version, best_build)) => (version, build) > (best_version, best_build),
        };
        if better {
            best = Some((release, version, build));
        }
    }
    best.map(|(release, _, _)| release)
}

fn parse_github_release(payload: &Value, agent: &ureq::Agent) -> Result<UpdateManifest, String> {
    let tag = payload
        .get("tag_name")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .trim();
    let version = if parse_semver(tag).is_some() {
        tag.trim_start_matches(['v', 'V']).to_string()
    } else {
        // Support tags like "voicetyper-windows-85" by checking release name for SemVer
        let name = payload.get("name").and_then(|v| v.as_str()).unwrap_or("");
        name.split_whitespace()
            .find(|tok| parse_semver(tok).is_some())
            .map(|t| t.trim_start_matches(['v', 'V']).to_string())
            .unwrap_or_else(|| tag.to_string())
    };

    let assets = payload
        .get("assets")
        .and_then(|a| a.as_array())
        .ok_or_else(|| "Wydanie GitHub nie zawiera załączników instalatora.".to_string())?;

    let expected_setup = format!("{}.exe", product::INSTALLER_BASE_NAME);
    let mut setup_url = None;
    let mut setup_size = 0u64;
    let mut sha_url = None;

    for asset in assets {
        let name = asset.get("name").and_then(|n| n.as_str()).unwrap_or("");
        let dl = asset
            .get("browser_download_url")
            .and_then(|u| u.as_str())
            .unwrap_or("");
        if name.eq_ignore_ascii_case(&expected_setup) {
            setup_url = Some(dl.to_string());
            setup_size = asset.get("size").and_then(|s| s.as_u64()).unwrap_or(0);
        } else if name.eq_ignore_ascii_case("SHA256SUMS.txt") {
            sha_url = Some(dl.to_string());
        }
    }

    let download_url = setup_url
        .ok_or_else(|| format!("Brak pliku instalatora {expected_setup} w wydaniu."))?;
    validate_https_url(&download_url)?;

    let sha_endpoint = sha_url.ok_or_else(|| {
        "Wydanie nie zawiera pliku SHA256SUMS.txt — odrzucono ze względów bezpieczeństwa."
            .to_string()
    })?;
    validate_https_url(&sha_endpoint)?;

    let sha_text = agent
        .get(&sha_endpoint)
        .set(
            "User-Agent",
            &format!("{}/{}", product::PRODUCT_NAME, product::PRODUCT_VERSION),
        )
        .call()
        .map_err(map_update_http_error)?
        .into_string()
        .map_err(|e| format!("Błąd odczytu SHA256SUMS.txt: {e}"))?;

    let sha256 = extract_sha256_for_filename(&sha_text, &expected_setup).ok_or_else(|| {
        format!("Nie znaleziono sumy SHA-256 dla {expected_setup} w SHA256SUMS.txt.")
    })?;

    Ok(UpdateManifest {
        version,
        build: parse_build_number(tag),
        download_url,
        sha256,
        notes: payload
            .get("body")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .trim()
            .to_string(),
        published_at: payload
            .get("published_at")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string(),
        size_bytes: setup_size,
    })
}

pub fn extract_sha256_for_filename(sha_sums_content: &str, filename: &str) -> Option<String> {
    for line in sha_sums_content.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        let mut parts = trimmed.split_whitespace();
        let hash = parts.next()?;
        let name = parts.next().unwrap_or("").trim_start_matches('*');
        if is_valid_sha256_hex(hash) && name.eq_ignore_ascii_case(filename) {
            return Some(hash.to_ascii_lowercase());
        }
    }
    None
}

/// Download the update installer in the background, reporting progress and enforcing SHA-256 match.
pub fn download_and_verify_update<F>(
    manifest: &UpdateManifest,
    cancel: Arc<AtomicBool>,
    mut on_progress: F,
) -> Result<PathBuf, String>
where
    F: FnMut(u64, u64),
{
    validate_https_url(&manifest.download_url)?;
    let expected_sha = manifest.sha256.trim().to_ascii_lowercase();
    if !is_valid_sha256_hex(&expected_sha) {
        return Err("Odrzucono pobieranie: brak prawidłowej sumy kontrolnej SHA-256.".to_string());
    }

    fs::create_dir_all(product::updates_dir())
        .map_err(|e| format!("Nie udało się utworzyć katalogu aktualizacji: {e}"))?;

    let safe_ver: String = manifest
        .version
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '-' | '_'))
        .collect();
    let final_path = product::updates_dir().join(format!(
        "{}-{}.exe",
        product::INSTALLER_BASE_NAME,
        if safe_ver.is_empty() { "latest" } else { &safe_ver }
    ));
    let tmp_path = final_path.with_extension("exe.part");

    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(15))
        .build();
    let resp = agent
        .get(&manifest.download_url)
        .set(
            "User-Agent",
            &format!("{}/{}", product::PRODUCT_NAME, product::PRODUCT_VERSION),
        )
        .call()
        .map_err(map_update_http_error)?;

    let total = resp
        .header("Content-Length")
        .and_then(|s| s.parse::<u64>().ok())
        .unwrap_or(manifest.size_bytes);

    let mut reader = resp.into_reader();
    let mut file = File::create(&tmp_path)
        .map_err(|e| format!("Nie udało się utworzyć pliku tymczasowego aktualizacji: {e}"))?;
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 65536];
    let mut downloaded = 0u64;

    loop {
        if cancel.load(Ordering::Relaxed) {
            drop(file);
            let _ = fs::remove_file(&tmp_path);
            return Err("Pobieranie aktualizacji zostało anulowane.".to_string());
        }
        let n = reader
            .read(&mut buf)
            .map_err(|e| format!("Błąd pobierania pliku aktualizacji: {e}"))?;
        if n == 0 {
            break;
        }
        file.write_all(&buf[..n])
            .map_err(|e| format!("Błąd zapisu pliku aktualizacji: {e}"))?;
        hasher.update(&buf[..n]);
        downloaded += n as u64;
        on_progress(downloaded, total);
    }
    file.sync_all().map_err(|e| format!("Błąd zapisu pliku: {e}"))?;
    drop(file);

    let actual_sha = hex::encode(hasher.finalize());
    if actual_sha != expected_sha {
        let _ = fs::remove_file(&tmp_path);
        logging::log_error(
            "updater",
            &format!("SHA-256 mismatch: expected {expected_sha}, got {actual_sha}"),
        );
        return Err(format!(
            "Błąd weryfikacji integralności SHA-256! Plik został usunięty.\nOczekiwano: {}\nOtrzymano: {}",
            &expected_sha[..16],
            &actual_sha[..16]
        ));
    }

    let _ = fs::remove_file(&final_path);
    fs::rename(&tmp_path, &final_path)
        .map_err(|e| format!("Nie udało się zapisać zweryfikowanego instalatora: {e}"))?;

    logging::log_info(
        "updater",
        &format!(
            "Verified installer {} (SHA-256 {}...)",
            final_path.display(),
            &actual_sha[..12]
        ),
    );
    Ok(final_path)
}

/// Verify SHA-256 of an arbitrary local file (used before executing installer).
pub fn verify_file_sha256(path: &Path, expected_hex: &str) -> Result<bool, String> {
    let mut file = File::open(path).map_err(|e| format!("Nie można otworzyć pliku: {e}"))?;
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 65536];
    loop {
        let n = file.read(&mut buf).map_err(|e| format!("Błąd odczytu: {e}"))?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    let actual = hex::encode(hasher.finalize());
    Ok(actual.eq_ignore_ascii_case(expected_hex.trim()))
}

/// Launch a verified installer after explicit user confirmation.
pub fn launch_verified_installer(installer_path: &Path, expected_sha256: &str) -> Result<(), String> {
    if !verify_file_sha256(installer_path, expected_sha256)? {
        return Err("Ponowna weryfikacja SHA-256 przed uruchomieniem instalatora nie powiodła się.".to_string());
    }
    Command::new(installer_path)
        .arg("/CLOSEAPPLICATIONS")
        .arg("/RESTARTAPPLICATIONS")
        .spawn()
        .map_err(|e| format!("Nie udało się uruchomić instalatora: {e}"))?;
    Ok(())
}

fn map_update_http_error(err: ureq::Error) -> String {
    match err {
        ureq::Error::Status(403, _) | ureq::Error::Status(429, _) => {
            "Przekroczono chwilowy limit zapytań serwera aktualizacji (spróbuj ponownie za kilka minut)."
                .to_string()
        }
        ureq::Error::Status(404, _) => {
            "Nie znaleziono manifestu lub stabilnego wydania pod wskazanym adresem (HTTP 404)."
                .to_string()
        }
        ureq::Error::Status(code, _) => {
            format!("Serwer aktualizacji zwrócił błąd HTTP {code}.")
        }
        ureq::Error::Transport(_) => {
            "Brak połączenia z internetem lub serwer aktualizacji jest chwilowo niedostępny."
                .to_string()
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn semver_comparison_works() {
        assert!(is_newer_version("2.0.0", "2.0.1"));
        assert!(is_newer_version("2.0.0", "v2.1.0"));
        assert!(is_newer_version("1.9.9", "2.0.0"));
        assert!(!is_newer_version("2.0.0", "2.0.0"));
        assert!(!is_newer_version("2.1.0", "2.0.9"));
    }

    #[test]
    fn parses_build_numbers_from_tags() {
        assert_eq!(parse_build_number("v2.3.1-build.112"), 112);
        assert_eq!(parse_build_number("VoiceTyper v2.3.1 (build 112)"), 112);
        assert_eq!(parse_build_number("v2.3.1"), 0);
        assert_eq!(parse_build_number("voicetyper-windows-85"), 85);
    }

    #[test]
    fn offers_newer_builds_of_the_same_version() {
        let mut manifest = UpdateManifest {
            version: "2.3.1".to_string(),
            build: 112,
            download_url: "https://github.com/rejson59/voice-typer/releases/download/v2.3.1-build.112/VoiceTyper-Setup.exe".to_string(),
            sha256: "a".repeat(64),
            notes: String::new(),
            published_at: String::new(),
            size_bytes: 1,
        };
        // Same version, newer build → update (this project publishes one release per merge).
        assert!(is_update_available("2.3.1", 105, &manifest));
        assert!(!is_update_available("2.3.1", 112, &manifest));
        // Unknown local build numbers never trigger a phantom update.
        assert!(!is_update_available("2.3.1", 0, &manifest));
        // Newer semantic version always wins.
        manifest.version = "2.3.2".to_string();
        manifest.build = 120;
        assert!(is_update_available("2.3.1", 112, &manifest));
        assert!(!is_update_available("2.3.3", 1, &manifest));
    }

    #[test]
    fn picks_newest_stable_release_from_a_list_payload() {
        let releases: Vec<Value> = serde_json::from_str(
            r#"[
              {"tag_name": "v2.3.2-build.114", "name": "VoiceTyper v2.3.2 (build 114)", "prerelease": false, "draft": false},
              {"tag_name": "voicetyper-windows-85", "name": "VoiceTyper v1.0.0 (build 85)", "prerelease": false, "draft": false},
              {"tag_name": "voicetyper-windows-82", "name": "VoiceTyper v1.0.0 (build 82)", "prerelease": true, "draft": false},
              {"tag_name": "v9.9.9-build.900", "name": "VoiceTyper v9.9.9 (build 900)", "prerelease": false, "draft": true}
            ]"#,
        )
        .unwrap();
        let best = pick_best_release(&releases, ReleaseChannel::Stable).expect("stable release");
        assert_eq!(
            best.get("tag_name").and_then(|v| v.as_str()),
            Some("v2.3.2-build.114")
        );
        // Only pre-releases → nothing to offer (the legacy "Testowe" channel case).
        let only_pre: Vec<Value> = serde_json::from_str(
            r#"[{"tag_name": "voicetyper-windows-82", "name": "x v1.0.0 (build 82)", "prerelease": true}]"#,
        )
        .unwrap();
        assert!(pick_best_release(&only_pre, ReleaseChannel::Stable).is_none());
        // ...but the preview channel does offer it.
        let preview = pick_best_release(&only_pre, ReleaseChannel::Preview).expect("pre-release");
        assert_eq!(
            preview.get("tag_name").and_then(|v| v.as_str()),
            Some("voicetyper-windows-82")
        );
    }

    #[test]
    fn reads_version_and_build_from_both_tag_styles() {
        let current: Value = serde_json::from_str(
            r#"{"tag_name": "v2.3.2-build.114", "name": "VoiceTyper v2.3.2 (build 114)"}"#,
        )
        .unwrap();
        assert_eq!(release_version_and_build(&current), Some(((2, 3, 2), 114)));
        let legacy: Value = serde_json::from_str(
            r#"{"tag_name": "voicetyper-windows-85", "name": "VoiceTyper v1.0.0 (build 85)"}"#,
        )
        .unwrap();
        assert_eq!(release_version_and_build(&legacy), Some(((1, 0, 0), 85)));
        // Version-less legacy tag: ranked by build, never treated as the newest version.
        let bare: Value =
            serde_json::from_str(r#"{"tag_name": "voicetyper-windows-85", "name": ""}"#).unwrap();
        assert_eq!(release_version_and_build(&bare), Some(((0, 0, 0), 85)));
    }

    #[test]
    fn extracts_sha256_from_sums_file() {
        let hash = "a".repeat(64);
        let text = format!("{hash}  VoiceTyper-Setup.exe\n");
        assert_eq!(
            extract_sha256_for_filename(&text, "VoiceTyper-Setup.exe").as_deref(),
            Some(hash.as_str())
        );
        assert!(extract_sha256_for_filename(&text, "other.exe").is_none());
    }

    #[test]
    fn rejects_non_https_and_invalid_sha256() {
        assert!(validate_https_url("http://example.com/manifest.json").is_err());
        assert!(validate_https_url("https://rejson59.github.io/voice-typer/update-manifest.json").is_ok());
        assert!(!is_valid_sha256_hex("not-a-hash"));
        assert!(is_valid_sha256_hex(&"0123456789abcdef".repeat(4)));
    }

    #[test]
    fn verifies_local_file_sha256() {
        let tmp = std::env::temp_dir().join(format!("vt_sha_test_{}.bin", std::process::id()));
        fs::write(&tmp, b"VoiceTyper release payload").unwrap();
        let mut h = Sha256::new();
        h.update(b"VoiceTyper release payload");
        let good = hex::encode(h.finalize());
        assert!(verify_file_sha256(&tmp, &good).unwrap());
        assert!(!verify_file_sha256(&tmp, &"0".repeat(64)).unwrap());
        let _ = fs::remove_file(&tmp);
    }
}
