//! System tray icon & native desktop menu integration.

use crate::sidecar::SidecarManager;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager};

pub fn setup_tray(app: &AppHandle) -> tauri::Result<()> {
    let show_item = MenuItem::with_id(app, "show", "打开 UltraKB 工作台", true, None::<&str>)?;
    let hide_item = MenuItem::with_id(app, "hide", "最小化到托盘", true, None::<&str>)?;
    let restart_item = MenuItem::with_id(app, "restart_sidecar", "重启本地 Sidecar", true, None::<&str>)?;
    let quit_item = MenuItem::with_id(app, "quit", "安全退出 UltraKB", true, None::<&str>)?;

    let menu = Menu::with_items(app, &[&show_item, &hide_item, &restart_item, &quit_item])?;

    let mut builder = TrayIconBuilder::with_id("ultrakb-tray")
        .menu(&menu)
        .tooltip("UltraKB — Knowledge Workbench")
        .on_menu_event(|app, event| match event.id.as_ref() {
            "show" => focus_main_window(app),
            "hide" => {
                if let Some(win) = app.get_webview_window("main") {
                    let _ = win.hide();
                }
            }
            "restart_sidecar" => {
                if let Some(mgr) = app.try_state::<SidecarManager>() {
                    let mgr_clone = mgr.inner().clone();
                    let app = app.clone();
                    std::thread::spawn(move || {
                        crate::restart_sidecar_and_notify(&app, &mgr_clone);
                    });
                }
            }
            "quit" => {
                if let Some(mgr) = app.try_state::<SidecarManager>() {
                    mgr.shutdown();
                }
                app.exit(0);
            }
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                focus_main_window(tray.app_handle());
            }
        });

    if let Some(icon) = app.default_window_icon().cloned() {
        builder = builder.icon(icon);
    }

    let _tray = builder.build(app)?;
    Ok(())
}

pub fn focus_main_window(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.show();
        let _ = win.unminimize();
        let _ = win.set_focus();
    }
}
