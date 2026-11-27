//! Tauri IPC commands exposed strictly to the trusted main WebView.

use crate::sidecar::{SidecarConnection, SidecarManager};
use serde::Serialize;
use std::env;
use tauri::{AppHandle, Manager, State, WebviewWindow};
use tauri_plugin_dialog::DialogExt;

pub const WEBVIEW2_OFFLINE_DOWNLOAD_URL: &str =
    "https://developer.microsoft.com/en-us/microsoft-edge/webview2/#download-section";

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RuntimeEnvironmentInfo {
    pub os: String,
    pub arch: String,
    pub webkit_dmabuf_disabled: bool,
    pub webkit_dmabuf_hint: Option<String>,
    pub webview2_installed: Option<bool>,
    pub webview2_version: Option<String>,
    pub webview2_download_url: Option<String>,
    pub webview2_hint: Option<String>,
}

/// Probe Windows Registry for Microsoft Edge WebView2 Evergreen Runtime installation.
/// Checks both HKLM (WOW6432Node & native) and HKCU Evergreen client keys.
#[cfg(windows)]
pub fn detect_windows_webview2() -> (bool, Option<String>) {
    use windows_sys::Win32::System::Registry::{
        RegCloseKey, RegOpenKeyExW, RegQueryValueExW, HKEY, HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE,
        KEY_READ, REG_SZ,
    };

    fn to_wide(s: &str) -> Vec<u16> {
        s.encode_utf16().chain(std::iter::once(0)).collect()
    }

    fn query_pv(root: HKEY, subkey: &str) -> Option<String> {
        let subkey_w = to_wide(subkey);
        let value_w = to_wide("pv");
        let mut hkey: HKEY = std::ptr::null_mut();
        let open_status =
            unsafe { RegOpenKeyExW(root, subkey_w.as_ptr(), 0, KEY_READ, &mut hkey) };
        if open_status != 0 {
            return None;
        }

        let mut data_type: u32 = 0;
        let mut buf = [0u16; 256];
        let mut byte_len = (buf.len() * std::mem::size_of::<u16>()) as u32;
        let query_status = unsafe {
            RegQueryValueExW(
                hkey,
                value_w.as_ptr(),
                std::ptr::null_mut(),
                &mut data_type,
                buf.as_mut_ptr() as *mut u8,
                &mut byte_len,
            )
        };
        unsafe {
            RegCloseKey(hkey);
        }

        if query_status != 0 || data_type != REG_SZ {
            return None;
        }

        let units = (byte_len as usize) / std::mem::size_of::<u16>();
        let trimmed_len = buf[..units]
            .iter()
            .position(|&c| c == 0)
            .unwrap_or(units);
        let version = String::from_utf16_lossy(&buf[..trimmed_len]).trim().to_string();
        if version.is_empty() || version == "0.0.0.0" {
            None
        } else {
            Some(version)
        }
    }

    const CANDIDATES: &[(HKEY, &str)] = &[
        (
            HKEY_LOCAL_MACHINE,
            r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",
        ),
        (
            HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",
        ),
        (
            HKEY_CURRENT_USER,
            r"Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",
        ),
    ];

    for &(root, subkey) in CANDIDATES {
        if let Some(version) = query_pv(root, subkey) {
            return (true, Some(version));
        }
    }
    (false, None)
}

#[cfg(not(windows))]
pub fn detect_windows_webview2() -> (bool, Option<String>) {
    (false, None)
}

/// Detect platform-specific rendering environment status (Linux WebKitGTK DMA-BUF & Windows WebView2).
pub fn inspect_runtime_environment(
    os: &str,
    arch: &str,
    dmabuf_env: Option<&str>,
    webview2_probe: Option<(bool, Option<String>)>,
) -> RuntimeEnvironmentInfo {
    let webkit_dmabuf_disabled = matches!(dmabuf_env, Some("1") | Some("true") | Some("TRUE"));
    let webkit_dmabuf_hint = if os == "linux" && !webkit_dmabuf_disabled {
        Some(
            "Linux WebKitGTK 环境下若遇到白屏或 GPU 渲染闪烁，请设置环境变量 WEBKIT_DISABLE_DMABUF_RENDERER=1 后重启。"
                .to_string(),
        )
    } else {
        None
    };

    let (webview2_installed, webview2_version, webview2_download_url, webview2_hint) =
        if os == "windows" {
            let (installed, version) = webview2_probe.unwrap_or((false, None));
            if installed {
                (Some(true), version, None, None)
            } else {
                (
                    Some(false),
                    None,
                    Some(WEBVIEW2_OFFLINE_DOWNLOAD_URL.to_string()),
                    Some(
                        "未检测到 Microsoft Edge WebView2 Evergreen 运行时，请下载离线安装包完成安装后重启 UltraKB。"
                            .to_string(),
                    ),
                )
            }
        } else {
            (None, None, None, None)
        };

    RuntimeEnvironmentInfo {
        os: os.to_string(),
        arch: arch.to_string(),
        webkit_dmabuf_disabled,
        webkit_dmabuf_hint,
        webview2_installed,
        webview2_version,
        webview2_download_url,
        webview2_hint,
    }
}

/// Return local Sidecar connection details (`baseUrl` + `token`) exclusively to the trusted main window.
#[tauri::command]
pub fn get_sidecar_connection(
    window: WebviewWindow,
    sidecar: State<'_, SidecarManager>,
) -> Result<SidecarConnection, String> {
    if window.label() != "main" {
        return Err("Unauthorized window requested Sidecar credentials".to_string());
    }
    Ok(sidecar.connection())
}

/// Restart the local Sidecar process and return fresh connection info.
#[tauri::command]
pub async fn restart_sidecar(
    window: WebviewWindow,
    sidecar: State<'_, SidecarManager>,
) -> Result<SidecarConnection, String> {
    if window.label() != "main" {
        return Err("Unauthorized window requested Sidecar restart".to_string());
    }
    let mgr = sidecar.inner().clone();
    let app = window.app_handle().clone();
    tauri::async_runtime::spawn_blocking(move || crate::restart_sidecar_and_notify(&app, &mgr))
        .await
        .map_err(|e| format!("Failed to join sidecar restart task: {e}"))
}

/// Open native file or directory picker for zero-copy local import.
#[tauri::command]
pub async fn pick_import_paths(
    app: AppHandle,
    directories: Option<bool>,
) -> Result<Vec<String>, String> {
    let pick_dirs = directories.unwrap_or(false);
    let (tx, rx) = std::sync::mpsc::channel::<Vec<String>>();

    if pick_dirs {
        app.dialog()
            .file()
            .set_title("选择要导入的本地目录")
            .pick_folders(move |folders| {
                let paths = folders
                    .unwrap_or_default()
                    .into_iter()
                    .filter_map(|p| p.into_path().ok())
                    .map(|p| p.to_string_lossy().to_string())
                    .collect();
                let _ = tx.send(paths);
            });
    } else {
        app.dialog()
            .file()
            .set_title("选择要导入的文档")
            .add_filter(
                "UltraKB 文档",
                &[
                    "pdf", "md", "markdown", "txt", "docx", "doc", "pptx", "ppt", "xlsx", "xls",
                    "html", "htm", "csv", "xml", "caj", "kdh",
                ],
            )
            .pick_files(move |files| {
                let paths = files
                    .unwrap_or_default()
                    .into_iter()
                    .filter_map(|p| p.into_path().ok())
                    .map(|p| p.to_string_lossy().to_string())
                    .collect();
                let _ = tx.send(paths);
            });
    }

    tauri::async_runtime::spawn_blocking(move || rx.recv().unwrap_or_default())
        .await
        .map_err(|e| format!("Dialog failed: {e}"))
}

/// Open a native single-directory picker (e.g. open/create KB at a custom path).
#[tauri::command]
pub async fn pick_directory(
    app: AppHandle,
    title: Option<String>,
) -> Result<Option<String>, String> {
    let (tx, rx) = std::sync::mpsc::channel::<Option<String>>();
    let dialog_title = title.unwrap_or_else(|| "选择知识库目录".to_string());

    app.dialog()
        .file()
        .set_title(dialog_title)
        .pick_folder(move |folder| {
            let path = folder
                .and_then(|p| p.into_path().ok())
                .map(|p| p.to_string_lossy().to_string());
            let _ = tx.send(path);
        });

    tauri::async_runtime::spawn_blocking(move || rx.recv().unwrap_or(None))
        .await
        .map_err(|e| format!("Directory dialog failed: {e}"))
}

/// Return platform diagnostics such as Linux WebKitGTK DMA-BUF status and Windows WebView2 detection.
#[tauri::command]
pub fn get_runtime_environment() -> RuntimeEnvironmentInfo {
    let dmabuf = env::var("WEBKIT_DISABLE_DMABUF_RENDERER").ok();
    let webview2_probe = if env::consts::OS == "windows" {
        Some(detect_windows_webview2())
    } else {
        None
    };
    inspect_runtime_environment(
        env::consts::OS,
        env::consts::ARCH,
        dmabuf.as_deref(),
        webview2_probe,
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn linux_dmabuf_hint_triggers_only_when_unset() {
        let unset = inspect_runtime_environment("linux", "x86_64", None, None);
        assert!(!unset.webkit_dmabuf_disabled);
        assert!(unset.webkit_dmabuf_hint.is_some());
        assert_eq!(unset.webview2_installed, None);

        let disabled = inspect_runtime_environment("linux", "x86_64", Some("1"), None);
        assert!(disabled.webkit_dmabuf_disabled);
        assert!(disabled.webkit_dmabuf_hint.is_none());

        let mac = inspect_runtime_environment("macos", "aarch64", None, None);
        assert!(mac.webkit_dmabuf_hint.is_none());
        assert_eq!(mac.webview2_installed, None);
    }

    #[test]
    fn windows_webview2_reports_installed_and_missing_states() {
        let installed = inspect_runtime_environment(
            "windows",
            "x86_64",
            None,
            Some((true, Some("131.0.2903.70".to_string()))),
        );
        assert_eq!(installed.webview2_installed, Some(true));
        assert_eq!(installed.webview2_version.as_deref(), Some("131.0.2903.70"));
        assert!(installed.webview2_hint.is_none());
        assert!(installed.webview2_download_url.is_none());

        let missing =
            inspect_runtime_environment("windows", "x86_64", None, Some((false, None)));
        assert_eq!(missing.webview2_installed, Some(false));
        assert!(missing.webview2_version.is_none());
        assert!(missing.webview2_hint.is_some());
        assert_eq!(
            missing.webview2_download_url.as_deref(),
            Some(WEBVIEW2_OFFLINE_DOWNLOAD_URL)
        );
    }
}
