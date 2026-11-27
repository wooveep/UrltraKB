pub mod asset_proxy;
pub mod commands;
pub mod sidecar;
pub mod tray;

use crate::asset_proxy::handle_asset_protocol;
use crate::sidecar::{SidecarConnection, SidecarManager};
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
        ])
        .build(tauri::generate_context!())
        .expect("error while building UltraKB Tauri application");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            if let Some(mgr) = app_handle.try_state::<SidecarManager>() {
                mgr.shutdown();
            }
        }
    });
}
