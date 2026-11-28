pub mod asset_proxy;
pub mod commands;
mod office_export;
pub mod sidecar;
pub mod tray;

use crate::asset_proxy::handle_asset_protocol;
use crate::sidecar::{SidecarConnection, SidecarManager};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tauri::{AppHandle, Emitter, Manager, RunEvent};

pub const SIDECAR_READY_EVENT: &str = "sidecar://ready";

fn notify_sidecar_changed(app: &AppHandle) {
    let _ = app.emit_to("main", SIDECAR_READY_EVENT, ());
}

pub(crate) fn restart_sidecar_and_notify(
    app: &AppHandle,
    manager: &SidecarManager,
) -> SidecarConnection {
    let connection = manager.restart();
    notify_sidecar_changed(app);
    connection
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let sidecar_manager = SidecarManager::new_deferred();
    let protocol_sidecar = sidecar_manager.clone();
    let setup_sidecar = sidecar_manager.clone();
    let exit_sidecar = sidecar_manager.clone();

    let app = tauri::Builder::default()
        .manage(sidecar_manager)
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            tray::focus_main_window(app);
        }))
        .register_uri_scheme_protocol("ultrakb-asset", move |_ctx, request| {
            handle_asset_protocol(&protocol_sidecar, request)
        })
        .setup(move |app| {
            let resource_dir = app.path().resource_dir().ok();
            let app_handle = app.handle().clone();
            // Non-blocking background Sidecar startup so the main window renders immediately.
            std::thread::spawn(move || {
                let connection = setup_sidecar.initialize(resource_dir);
                if let Some(reason) = connection.status_message {
                    eprintln!("UltraKB Sidecar startup: {reason}");
                }
                notify_sidecar_changed(&app_handle);
            });
            // System tray setup is best-effort on headless Linux environments.
            let _ = tray::setup_tray(app.handle());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            commands::get_sidecar_connection,
            commands::restart_sidecar,
            commands::pick_import_paths,
            commands::pick_directory,
            commands::get_runtime_environment,
            office_export::save_office_export,
        ])
        .build(tauri::generate_context!())
        .expect("error while building UltraKB Tauri application");

    let exit_ready = Arc::new(AtomicBool::new(false));
    let mut shutting_down = false;
    app.run(move |app_handle, event| {
        if let RunEvent::ExitRequested { api, code, .. } = event {
            if exit_ready.load(Ordering::Acquire) || code == Some(tauri::RESTART_EXIT_CODE) {
                return;
            }
            api.prevent_exit();
            if shutting_down {
                return;
            }
            shutting_down = true;
            exit_sidecar.request_shutdown();
            // Destroy the WebView before stopping the Sidecar so open event streams close.
            if let Some(window) = app_handle.get_webview_window("main") {
                let _ = window.destroy();
            }
            let manager = exit_sidecar.clone();
            let app = app_handle.clone();
            let ready = exit_ready.clone();
            std::thread::spawn(move || {
                manager.shutdown();
                ready.store(true, Ordering::Release);
                app.exit(code.unwrap_or(0));
            });
        }
    });
}
