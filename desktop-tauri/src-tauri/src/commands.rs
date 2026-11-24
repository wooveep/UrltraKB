//! Tauri IPC commands exposed strictly to the trusted main WebView.

use crate::sidecar::{SidecarConnection, SidecarManager};
use serde::Serialize;
use std::env;
use tauri::{AppHandle, State, WebviewWindow};
use tauri_plugin_dialog::DialogExt;

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RuntimeEnvironmentInfo {
    pub os: String,
    pub arch: String,
    pub webkit_dmabuf_disabled: bool,
    pub webkit_dmabuf_hint: Option<String>,
    pub webview2_hint: Option<String>,
}

/// Detect platform-specific rendering environment notes (e.g. Linux WebKitGTK DMA-BUF fallback).
pub fn inspect_runtime_environment(os: &str, arch: &str, dmabuf_env: Option<&str>) -> RuntimeEnvironmentInfo {
    let webkit_dmabuf_disabled = matches!(dmabuf_env, Some("1") | Some("true") | Some("TRUE"));
    let webkit_dmabuf_hint = if os == "linux" && !webkit_dmabuf_disabled {
        Some(
            "Linux WebKitGTK 环境下若遇到白屏或 GPU 渲染闪烁，请设置环境变量 WEBKIT_DISABLE_DMABUF_RENDERER=1 后重启。"
                .to_string(),
        )
    } else {
        None
    };

    let webview2_hint = if os == "windows" {
        Some("Windows 便携版依赖 Evergreen WebView2 Runtime；如遇启动异常请安装 Microsoft Edge WebView2 运行时。".to_string())
    } else {
        None
    };

    RuntimeEnvironmentInfo {
        os: os.to_string(),
        arch: arch.to_string(),
        webkit_dmabuf_disabled,
        webkit_dmabuf_hint,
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
    tauri::async_runtime::spawn_blocking(move || mgr.restart())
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
                    "html", "htm", "csv", "json",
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

/// Return platform diagnostics such as Linux WebKitGTK DMA-BUF hint.
#[tauri::command]
pub fn get_runtime_environment() -> RuntimeEnvironmentInfo {
    let dmabuf = env::var("WEBKIT_DISABLE_DMABUF_RENDERER").ok();
    inspect_runtime_environment(env::consts::OS, env::consts::ARCH, dmabuf.as_deref())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn linux_dmabuf_hint_triggers_only_when_unset() {
        let unset = inspect_runtime_environment("linux", "x86_64", None);
        assert!(!unset.webkit_dmabuf_disabled);
        assert!(unset.webkit_dmabuf_hint.is_some());

        let disabled = inspect_runtime_environment("linux", "x86_64", Some("1"));
        assert!(disabled.webkit_dmabuf_disabled);
        assert!(disabled.webkit_dmabuf_hint.is_none());

        let mac = inspect_runtime_environment("macos", "aarch64", None);
        assert!(mac.webkit_dmabuf_hint.is_none());
    }
}
