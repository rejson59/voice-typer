use serde::Deserialize;
use std::env;
use std::fs;
use std::path::Path;

#[derive(Deserialize)]
struct ProductMeta {
    name: String,
    app_id: String,
    installer_guid: String,
    version: String,
    description: String,
    publisher: String,
    copyright: String,
    exe_name: String,
    installer_base_name: String,
    shortcut_name: String,
    uninstall_name: String,
    data_dir_name: String,
    mutex_name: String,
    window_class_title: String,
    repo_slug: String,
    repo_url: String,
    website_url: String,
    update_manifest_url: String,
    releases_api_url: String,
    icon_ico: String,
    icon_png: String,
}

fn parse_ico_sizes(bytes: &[u8]) -> Vec<u16> {
    if bytes.len() < 6 {
        return Vec::new();
    }
    let count = u16::from_le_bytes([bytes[4], bytes[5]]) as usize;
    let mut sizes = Vec::with_capacity(count);
    for idx in 0..count {
        let offset = 6 + idx * 16;
        if offset + 16 > bytes.len() {
            break;
        }
        let w = bytes[offset] as u16;
        let width = if w == 0 { 256 } else { w };
        sizes.push(width);
    }
    sizes.sort_unstable();
    sizes
}

fn main() {
    println!("cargo:rerun-if-changed=product.json");
    println!("cargo:rerun-if-env-changed=VOICETYPER_BUILD");
    println!("cargo:rerun-if-changed=assets/voicetyper.ico");
    println!("cargo:rerun-if-changed=assets/voicetyper.png");
    println!("cargo:rerun-if-changed=assets/VoiceTyper.exe.manifest");

    let raw = fs::read_to_string("product.json")
        .expect("Missing product.json single source of truth");
    let meta: ProductMeta =
        serde_json::from_str(&raw).expect("Invalid JSON syntax in product.json");

    let pkg_version = env::var("CARGO_PKG_VERSION").unwrap_or_default();
    assert_eq!(
        meta.version, pkg_version,
        "Version mismatch: product.json ({}) != Cargo.toml ({})",
        meta.version, pkg_version
    );

    let ico_path = Path::new(&meta.icon_ico);
    assert!(
        ico_path.is_file(),
        "Missing application icon file: {}",
        meta.icon_ico
    );
    let ico_bytes = fs::read(ico_path).expect("Unable to read application .ico");
    let sizes = parse_ico_sizes(&ico_bytes);
    for required in [16u16, 32, 48, 256] {
        assert!(
            sizes.contains(&required),
            "Application .ico must contain {required}x{required} image; found {sizes:?}"
        );
    }
    assert!(
        Path::new(&meta.icon_png).is_file(),
        "Missing PNG icon asset: {}",
        meta.icon_png
    );

    // CI publishes one release per build ("v2.3.1-build.112"); the build number must be inside
    // the binary so the updater can tell two builds of the same semantic version apart.
    let build_number: u64 = env::var("VOICETYPER_BUILD")
        .ok()
        .map(|v| v.trim().to_string())
        .and_then(|v| v.parse::<u64>().ok())
        .unwrap_or(0);

    let out_dir = env::var("OUT_DIR").expect("OUT_DIR not set");
    let generated_path = Path::new(&out_dir).join("product_meta.rs");
    let code = format!(
        r#"// Auto-generated from product.json by build.rs — do not edit manually.
pub const PRODUCT_NAME: &str = {name:?};
pub const APP_ID: &str = {app_id:?};
pub const INSTALLER_GUID: &str = {installer_guid:?};
pub const PRODUCT_VERSION: &str = {version:?};
pub const PRODUCT_BUILD: u64 = {build_number};
pub const PRODUCT_DESCRIPTION: &str = {description:?};
pub const PUBLISHER: &str = {publisher:?};
pub const COPYRIGHT: &str = {copyright:?};
pub const EXE_NAME: &str = {exe_name:?};
pub const INSTALLER_BASE_NAME: &str = {installer_base_name:?};
pub const SHORTCUT_NAME: &str = {shortcut_name:?};
pub const UNINSTALL_NAME: &str = {uninstall_name:?};
pub const DATA_DIR_NAME: &str = {data_dir_name:?};
pub const MUTEX_NAME: &str = {mutex_name:?};
pub const WINDOW_TITLE: &str = {window_class_title:?};
pub const REPO_SLUG: &str = {repo_slug:?};
pub const REPO_URL: &str = {repo_url:?};
pub const WEBSITE_URL: &str = {website_url:?};
pub const UPDATE_MANIFEST_URL: &str = {update_manifest_url:?};
pub const RELEASES_API_URL: &str = {releases_api_url:?};
"#,
        name = meta.name,
        app_id = meta.app_id,
        installer_guid = meta.installer_guid,
        version = meta.version,
        build_number = build_number,
        description = meta.description,
        publisher = meta.publisher,
        copyright = meta.copyright,
        exe_name = meta.exe_name,
        installer_base_name = meta.installer_base_name,
        shortcut_name = meta.shortcut_name,
        uninstall_name = meta.uninstall_name,
        data_dir_name = meta.data_dir_name,
        mutex_name = meta.mutex_name,
        window_class_title = meta.window_class_title,
        repo_slug = meta.repo_slug,
        repo_url = meta.repo_url,
        website_url = meta.website_url,
        update_manifest_url = meta.update_manifest_url,
        releases_api_url = meta.releases_api_url,
    );
    fs::write(&generated_path, code).expect("Failed to write generated product_meta.rs");

    #[cfg(windows)]
    {
        let mut res = winresource::WindowsResource::new();
        res.set_icon(&meta.icon_ico);
        res.set("ProductName", &meta.name);
        res.set("FileDescription", &meta.description);
        res.set("CompanyName", &meta.publisher);
        res.set("LegalCopyright", &meta.copyright);
        res.set("OriginalFilename", &meta.exe_name);
        res.set("InternalName", &meta.name);
        res.set("ProductVersion", &meta.version);
        res.set("FileVersion", &meta.version);
        res.set_manifest_file("assets/VoiceTyper.exe.manifest");
        res.compile().expect("Failed to compile Windows VersionInfo / icon resource");
    }
}
