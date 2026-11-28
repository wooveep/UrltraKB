//! Download accepted Studio exports into a user-selected native save destination.

use crate::sidecar::SidecarManager;
use serde::Deserialize;
use std::io::{self, Read};
use std::path::Path;
use std::time::Duration;
use tauri::{State, WebviewWindow};
use tauri_plugin_dialog::DialogExt;
use tempfile::NamedTempFile;
use url::Url;

#[derive(Clone, Copy, Deserialize)]
#[serde(rename_all = "lowercase")]
enum OfficeFormat {
    Pptx,
    Docx,
}

impl OfficeFormat {
    fn extension(self) -> &'static str {
        match self {
            Self::Pptx => "pptx",
            Self::Docx => "docx",
        }
    }

    fn label(self) -> &'static str {
        match self {
            Self::Pptx => "PowerPoint 演示文稿",
            Self::Docx => "Word 文档",
        }
    }

    fn media_type(self) -> &'static str {
        match self {
            Self::Pptx => {
                "application/vnd.openxmlformats-officedocument.presentationml.presentation"
            }
            Self::Docx => "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        }
    }
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct OfficeExport {
    format: OfficeFormat,
    kb: String,
    name: String,
    content_version: Option<String>,
}

impl OfficeExport {
    fn validate(&self) -> Result<(), String> {
        if self.name.trim().is_empty()
            || self.name == "."
            || self.name == ".."
            || self.name.len() > 250
            || self.name.chars().any(|ch| {
                ch.is_control()
                    || matches!(ch, '/' | '\\' | ':' | '<' | '>' | '"' | '|' | '?' | '*')
            })
        {
            return Err("导出名称包含无效的文件名字符。".into());
        }
        if matches!(self.format, OfficeFormat::Docx)
            && self.content_version.as_deref().unwrap_or("").is_empty()
        {
            return Err("请先打开 Word 文档预览再导出。".into());
        }
        Ok(())
    }

    fn url(&self, base: &str) -> Result<Url, String> {
        let mut url = Url::parse(base).map_err(|_| "本地 Sidecar 地址无效。".to_string())?;
        if url.scheme() != "http" || url.host_str() != Some("127.0.0.1") {
            return Err("导出需要本地 Sidecar。".into());
        }
        {
            let mut path = url
                .path_segments_mut()
                .map_err(|_| "本地 Sidecar 地址无效。")?;
            path.clear().extend(["api", "v1"]);
            match self.format {
                OfficeFormat::Pptx => path.extend(["deck", &self.name, "pptx"]),
                OfficeFormat::Docx => path.extend(["docx", "documents", &self.name, "download"]),
            };
        }
        url.query_pairs_mut().clear().append_pair("kb", &self.kb);
        if let (OfficeFormat::Docx, Some(version)) = (self.format, &self.content_version) {
            url.query_pairs_mut()
                .append_pair("content_version", version);
        }
        Ok(url)
    }
}

fn read_export(url: Url, token: &str, format: OfficeFormat) -> Result<ureq::Response, String> {
    let agent = ureq::AgentBuilder::new()
        .redirects(0)
        .timeout(Duration::from_secs(60))
        .build();
    let response = match agent
        .get(url.as_str())
        .set("Authorization", &format!("Bearer {token}"))
        .set("Accept", format.media_type())
        .call()
    {
        Ok(response) => response,
        Err(ureq::Error::Status(status, response)) => {
            let detail =
                serde_json::from_reader::<_, serde_json::Value>(response.into_reader().take(8192))
                    .ok()
                    .and_then(|body| body["detail"].as_str().map(str::to_owned));
            return Err(format!(
                "HTTP {status}: {}",
                detail.as_deref().unwrap_or("导出失败。")
            ));
        }
        Err(_) => return Err("无法连接本地 Sidecar 来导出文件。".into()),
    };
    if response.status() != 200 || response.content_type() != format.media_type() {
        return Err("Sidecar 返回的文件格式不正确。".into());
    }
    Ok(response)
}

fn save_response(
    response: ureq::Response,
    destination: &Path,
    extension: &str,
) -> Result<String, String> {
    let parent = destination.parent().ok_or("保存位置无效。")?;
    let filename = destination.file_name().ok_or("保存名称无效。")?;
    let has_extension = destination
        .extension()
        .is_some_and(|suffix| suffix.eq_ignore_ascii_case(extension));
    let path = if has_extension {
        destination.to_path_buf()
    } else {
        let mut name = filename.to_os_string();
        name.push(format!(".{extension}"));
        destination.with_file_name(name)
    };
    let name = path
        .file_name()
        .expect("checked filename")
        .to_string_lossy()
        .into_owned();
    let expected = response
        .header("Content-Length")
        .and_then(|s| s.parse::<u64>().ok());
    let mut staging =
        NamedTempFile::new_in(parent).map_err(|e| format!("无法写入保存目录：{e}"))?;
    let count = io::copy(&mut response.into_reader(), &mut staging)
        .map_err(|e| format!("写入导出文件失败：{e}"))?;
    if count == 0 || expected.is_some_and(|size| count != size) {
        return Err("下载的 Office 文件不完整。".into());
    }
    if has_extension {
        staging.persist(path)
    } else {
        // The dialog did not confirm overwriting the filename with the added extension.
        staging.persist_noclobber(path)
    }
    .map_err(|e| format!("保存导出文件失败：{}", e.error))?;
    Ok(name)
}

#[tauri::command]
pub async fn save_office_export(
    window: WebviewWindow,
    sidecar: State<'_, SidecarManager>,
    request: OfficeExport,
) -> Result<Option<String>, String> {
    if window.label() != "main" {
        return Err("此窗口无法导出文档。".into());
    }
    request.validate()?;
    let manager = sidecar.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let extension = request.format.extension();
        let selected = window
            .dialog()
            .file()
            .set_parent(&window)
            .set_title(format!("导出 {}", request.format.label()))
            .set_file_name(format!("{}.{extension}", request.name))
            .add_filter(request.format.label(), &[extension])
            .blocking_save_file();
        let Some(path) = selected else {
            return Ok(None);
        };
        let destination = path.into_path().map_err(|e| e.to_string())?;
        let connection = manager.connection();
        if !connection.online {
            return Err("本地 Sidecar 尚未连接。".into());
        }
        let url = request.url(&connection.base_url)?;
        let response = read_export(url, &connection.token, request.format)?;
        save_response(response, &destination, extension).map(Some)
    })
    .await
    .map_err(|e| format!("导出任务失败：{e}"))?
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{BufRead, BufReader, Write};
    use std::net::TcpListener;

    #[test]
    fn docx_export_pins_the_preview_version_on_loopback() {
        let export = OfficeExport {
            format: OfficeFormat::Docx,
            kb: "研究资料".to_string(),
            name: "review".to_string(),
            content_version: Some("captured-revision".to_string()),
        };
        let url = export.url("http://127.0.0.1:8755").unwrap();
        assert_eq!(url.path(), "/api/v1/docx/documents/review/download");
        assert!(url
            .query_pairs()
            .any(|(key, value)| key == "kb" && value == "研究资料"));
        assert!(url
            .query_pairs()
            .any(|(key, value)| key == "content_version" && value == "captured-revision"));
    }

    #[test]
    fn pptx_export_saves_binary_bytes_under_the_selected_name() {
        let format = OfficeFormat::Pptx;
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let export = OfficeExport {
            format,
            kb: "demo".into(),
            name: "季度复盘 2026".into(),
            content_version: None,
        };
        let url = export
            .url(&format!("http://{}", listener.local_addr().unwrap()))
            .unwrap();
        let server = std::thread::spawn(move || {
            let (mut stream, _) = listener.accept().unwrap();
            let request = BufReader::new(&stream)
                .lines()
                .map_while(Result::ok)
                .take_while(|line| !line.is_empty())
                .collect::<Vec<_>>();
            assert!(request[0].contains("%E5%AD%A3%E5%BA%A6%E5%A4%8D%E7%9B%98%202026/pptx"));
            assert!(request
                .iter()
                .any(|line| line.eq_ignore_ascii_case("Authorization: Bearer test-token")));
            write!(
                stream,
                "HTTP/1.1 200 OK\r\nContent-Type: {}\r\nContent-Length: 5\r\n\r\n",
                format.media_type()
            )
            .unwrap();
            stream.write_all(b"PK\x03\x04\0").unwrap();
        });
        let directory = tempfile::tempdir().unwrap();
        let selected = directory.path().join("季度复盘");
        let response = read_export(url, "test-token", format).unwrap();
        let name = save_response(response, &selected, "pptx").unwrap();
        assert_eq!(name, "季度复盘.pptx");
        assert_eq!(
            std::fs::read(directory.path().join(name)).unwrap(),
            b"PK\x03\x04\0"
        );
        server.join().unwrap();
    }
}
