#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
#![deny(warnings)]

mod activity;
mod ai_polish;
mod audio;
mod autocorrect;
mod clipboard;
mod config;
mod controller;
mod hotkeys;
mod hud;
mod icons;
mod logging;
mod media_transcribe;
mod postprocess;
mod product;
mod snippets;
mod stt;
mod theme;
mod ui;
mod updater;
mod voice_commands;
mod win_integration;

use config::{ConfigStore, WindowGeometry};
use controller::AppController;
use std::env;
use std::process::ExitCode;
use std::sync::Arc;
use std::time::Duration;

fn parse_hold_ms(args: &[String]) -> u64 {
    for pair in args.windows(2) {
        if pair[0] == "--hold-ms" {
            if let Ok(ms) = pair[1].parse::<u64>() {
                return ms.min(30_000);
            }
        }
    }
    0
}

/// Automated post-build self-verification entrypoint (`--smoke-test`) used by CI and local QA.
fn run_smoke_test(args: &[String]) -> ExitCode {
    if let Err(err) = product::ensure_data_dirs() {
        logging::log_error("smoke_test", &format!("ensure_data_dirs failed: {err}"));
        return ExitCode::from(2);
    }
    let _log_path = logging::init_logging();

    let Some(_guard) = win_integration::SingleInstanceGuard::acquire() else {
        logging::log_info("smoke_test", "Single-instance guard blocked duplicate instance as expected");
        return ExitCode::from(10);
    };

    let Some(icon) = product::load_embedded_icon_data() else {
        logging::log_error("smoke_test", "Embedded PNG icon failed to decode");
        return ExitCode::from(3);
    };
    if icon.width != 256 || icon.height != 256 {
        logging::log_error("smoke_test", "Unexpected embedded icon dimensions");
        return ExitCode::from(4);
    }
    if product::EMBEDDED_ICON_ICO.len() < 22 || product::EMBEDDED_ICON_ICO[2] != 1 {
        logging::log_error("smoke_test", "Embedded ICO resource header invalid");
        return ExitCode::from(4);
    }

    let store = ConfigStore::load_default();
    if let Err(err) = store.save() {
        logging::log_error("smoke_test", &format!("Config atomic save failed: {err}"));
        return ExitCode::from(5);
    }
    if !store.path.is_file() {
        logging::log_error("smoke_test", "Config file missing in LocalAppData after save");
        return ExitCode::from(6);
    }

    let hold_ms = parse_hold_ms(args);
    if hold_ms > 0 {
        std::thread::sleep(Duration::from_millis(hold_ms));
    }

    if logging::session_error_count() > 0 {
        return ExitCode::from(7);
    }
    logging::log_info("smoke_test", "All smoke-test assertions passed cleanly");
    ExitCode::SUCCESS
}

fn main() -> ExitCode {
    let args: Vec<String> = env::args().collect();

    if args.iter().any(|a| a == "--version") {
        println!("{} {}", product::PRODUCT_NAME, product::PRODUCT_VERSION);
        return ExitCode::SUCCESS;
    }

    if args.iter().any(|a| a == "--smoke-test") {
        return run_smoke_test(&args);
    }

    let _ = product::ensure_data_dirs();
    let _log_path = logging::init_logging();

    // Enforce Single Instance via Win32 named mutex; restore existing window if already running.
    let Some(_instance_guard) = win_integration::SingleInstanceGuard::acquire() else {
        logging::log_info("single_instance", "Secondary launch detected — focusing existing window");
        win_integration::notify_existing_instance();
        return ExitCode::SUCCESS;
    };

    let store = ConfigStore::load_default();
    let start_minimized =
        store.data.start_minimized || args.iter().any(|a| a == "--minimized");

    // Restore saved window geometry safely clamped to currently connected monitors / DPI.
    let monitors = win_integration::enumerate_monitors();
    let default_geom = WindowGeometry {
        x: 160.0,
        y: 100.0,
        width: 1040.0,
        height: 700.0,
        maximized: false,
    };
    let clamped_geom = win_integration::clamp_geometry_to_monitors(
        store.data.window_geometry.unwrap_or(default_geom),
        &monitors,
        760.0,
        540.0,
    );

    let build_viewport = || {
        let mut vp = egui::ViewportBuilder::default()
            .with_title(product::WINDOW_TITLE)
            .with_app_id(product::APP_ID)
            .with_decorations(false)
            .with_visible(false) // Revealed on frame 1 after dark/light theme paints -> zero white flash
            .with_inner_size([clamped_geom.width, clamped_geom.height])
            .with_min_inner_size([760.0, 540.0])
            .with_position([clamped_geom.x, clamped_geom.y])
            .with_maximized(clamped_geom.maximized);

        if let Some(icon) = product::load_embedded_icon_data() {
            vp = vp.with_icon(Arc::new(icon));
        }
        vp
    };

    let centered = store.data.window_geometry.is_none();
    drop(store);

    logging::log_info("gui", "Starting native GUI runtime (Wgpu)");
    let wgpu_options = eframe::NativeOptions {
        viewport: build_viewport(),
        renderer: eframe::Renderer::Wgpu,
        hardware_acceleration: eframe::HardwareAcceleration::Preferred,
        centered,
        ..Default::default()
    };

    let run_result = eframe::run_native(
        product::WINDOW_TITLE,
        wgpu_options,
        Box::new(move |cc| {
            let ctrl = AppController::new(ConfigStore::load_default());
            logging::log_info("gui", "VoiceTyperApp initialized on Wgpu");
            Ok(Box::new(ui::VoiceTyperApp::new(cc, ctrl, start_minimized)))
        }),
    );

    if let Err(wgpu_err) = run_result {
        logging::log_warn(
            "gui",
            &format!("Hardware Wgpu backend unavailable ({wgpu_err}); trying software Wgpu adapter (WARP/CPU)"),
        );

        let warp_attempt = try_build_software_wgpu_setup().and_then(|(adapter_name, setup)| {
            let mut wgpu_cfg = eframe::egui_wgpu::WgpuConfiguration::default();
            wgpu_cfg.wgpu_setup = setup;
            let warp_options = eframe::NativeOptions {
                viewport: build_viewport(),
                renderer: eframe::Renderer::Wgpu,
                hardware_acceleration: eframe::HardwareAcceleration::Preferred,
                wgpu_options: wgpu_cfg,
                centered,
                ..Default::default()
            };
            eframe::run_native(
                product::WINDOW_TITLE,
                warp_options,
                Box::new(move |cc| {
                    let ctrl = AppController::new(ConfigStore::load_default());
                    logging::log_info(
                        "gui",
                        &format!("VoiceTyperApp initialized on Wgpu software fallback ({adapter_name})"),
                    );
                    Ok(Box::new(ui::VoiceTyperApp::new(cc, ctrl, start_minimized)))
                }),
            )
            .map_err(|e| e.to_string())
        });

        if let Err(warp_err) = warp_attempt {
            logging::log_warn(
                "gui",
                &format!("Software Wgpu adapter unavailable ({warp_err}); falling back to Glow"),
            );
            let glow_options = eframe::NativeOptions {
                viewport: build_viewport(),
                renderer: eframe::Renderer::Glow,
                hardware_acceleration: eframe::HardwareAcceleration::Preferred,
                centered,
                ..Default::default()
            };
            if let Err(glow_err) = eframe::run_native(
                product::WINDOW_TITLE,
                glow_options,
                Box::new(move |cc| {
                    let ctrl = AppController::new(ConfigStore::load_default());
                    logging::log_info("gui", "VoiceTyperApp initialized on Glow");
                    Ok(Box::new(ui::VoiceTyperApp::new(cc, ctrl, start_minimized)))
                }),
            ) {
                logging::log_error(
                    "gui",
                    &format!(
                        "All GUI backends failed — Wgpu: {wgpu_err} | Wgpu-WARP: {warp_err} | Glow: {glow_err}"
                    ),
                );
                return ExitCode::from(1);
            }
        }
    }

    ExitCode::SUCCESS
}

/// Build an explicit Wgpu software fallback adapter (e.g. Windows DirectX 12 WARP /
/// Microsoft Basic Render Driver) so VoiceTyper runs reliably on headless VMs, RDP
/// sessions, and PCs without a hardware DX12/Vulkan GPU.
fn try_build_software_wgpu_setup() -> Result<(String, eframe::egui_wgpu::WgpuSetup), String> {
    let wgpu_instance = eframe::wgpu::Instance::new(eframe::wgpu::InstanceDescriptor {
        backends: eframe::wgpu::Backends::DX12
            | eframe::wgpu::Backends::VULKAN
            | eframe::wgpu::Backends::GL,
        ..Default::default()
    });
    let adapter = pollster::block_on(wgpu_instance.request_adapter(
        &eframe::wgpu::RequestAdapterOptions {
            power_preference: eframe::wgpu::PowerPreference::LowPower,
            compatible_surface: None,
            force_fallback_adapter: true,
        },
    ))
    .ok_or_else(|| "No software/WARP Wgpu fallback adapter found".to_string())?;

    let adapter_name = adapter.get_info().name;
    let desc = eframe::wgpu::DeviceDescriptor {
        label: Some("VoiceTyper software fallback"),
        required_limits: eframe::wgpu::Limits::downlevel_webgl2_defaults()
            .using_resolution(adapter.limits()),
        ..Default::default()
    };
    let (device, queue) = pollster::block_on(adapter.request_device(&desc, None))
        .map_err(|e| format!("request_device failed on fallback adapter: {e}"))?;

    Ok((
        adapter_name,
        eframe::egui_wgpu::WgpuSetup::Existing {
            instance: Arc::new(wgpu_instance),
            adapter: Arc::new(adapter),
            device: Arc::new(device),
            queue: Arc::new(queue),
        },
    ))
}
