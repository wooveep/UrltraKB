//! Custom Tauri URI scheme `ultrakb-asset://` reverse proxy.
//!
//! Forwards allowlisted binary/HTML asset paths (`/api/v1/image`,
//! `/api/v1/document/source-image`, `/api/v1/output`, `/api/v1/graph/html`,
//! `/api/v1/deck/`) to the local Sidecar while injecting
//! `Authorization: Bearer <token>` on the Rust side so secrets never appear
//! in URL query strings or HTML attributes.

use crate::sidecar::SidecarManager;
use std::io::Read;
use std::time::Duration;
use tauri::http::{Request, Response, StatusCode};
use url::Url;

const ALLOWED_PATH_PREFIXES: &[&str] = &[
    "/api/v1/image",
    "/api/v1/document/source-image",
    "/api/v1/output",
    "/api/v1/graph/html",
    "/api/v1/deck/",
    "/api/v1/skill/",
];

/// Validate and resolve a `ultrakb-asset://` URI into a Sidecar target URL.
pub fn resolve_upstream_url(request_uri: &str, sidecar_base_url: &str) -> Result<String, (u16, String)> {
    let parsed = Url::parse(request_uri)
        .map_err(|e| (400, format!("Invalid ultrakb-asset URI: {e}")))?;

    if parsed.scheme() != "ultrakb-asset" {
        return Err((400, "Unsupported URI scheme".to_string()));
    }

    let path = parsed.path();
    if path.contains("..") || path.contains('\\') {
        return Err((400, "Path traversal is forbidden".to_string()));
    }

    let allowed = ALLOWED_PATH_PREFIXES
        .iter()
        .any(|prefix| path == *prefix || path.starts_with(prefix));
    if !allowed {
        return Err((
            403,
            format!("Path {path} is not allowlisted for ultrakb-asset proxy"),
        ));
    }

    let base = sidecar_base_url.trim_end_matches('/');
    let upstream = match parsed.query() {
        Some(q) if !q.is_empty() => format!("{base}{path}?{q}"),
        _ => format!("{base}{path}"),
    };
    Ok(upstream)
}

#[derive(Debug)]
pub struct ProxyPayload {
    pub status: u16,
    pub content_type: String,
    pub body: Vec<u8>,
}

/// Execute the upstream Sidecar request with Bearer auth header injection.
pub fn fetch_upstream_asset(
    request_uri: &str,
    sidecar_base_url: &str,
    token: &str,
) -> ProxyPayload {
    let upstream_url = match resolve_upstream_url(request_uri, sidecar_base_url) {
        Ok(u) => u,
        Err((status, msg)) => {
            return ProxyPayload {
                status,
                content_type: "text/plain; charset=utf-8".to_string(),
                body: msg.into_bytes(),
            };
        }
    };

    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(3))
        .timeout_read(Duration::from_secs(15))
        .build();

    match agent
        .get(&upstream_url)
        .set("Authorization", &format!("Bearer {token}"))
        .call()
    {
        Ok(resp) => {
            let status = resp.status();
            let content_type = resp
                .header("Content-Type")
                .unwrap_or("application/octet-stream")
                .to_string();
            let mut body = Vec::new();
            let _ = resp.into_reader().take(64 * 1024 * 1024).read_to_end(&mut body);
            ProxyPayload {
                status,
                content_type,
                body,
            }
        }
        Err(ureq::Error::Status(code, resp)) => {
            let content_type = resp
                .header("Content-Type")
                .unwrap_or("text/plain; charset=utf-8")
                .to_string();
            let mut body = Vec::new();
            let _ = resp.into_reader().take(1024 * 1024).read_to_end(&mut body);
            ProxyPayload {
                status: code,
                content_type,
                body,
            }
        }
        Err(err) => ProxyPayload {
            status: 502,
            content_type: "text/plain; charset=utf-8".to_string(),
            body: format!("Sidecar asset proxy failed: {err}").into_bytes(),
        },
    }
}

/// Tauri URI scheme protocol handler for `ultrakb-asset://`.
pub fn handle_asset_protocol(
    sidecar: &SidecarManager,
    request: Request<Vec<u8>>,
) -> Response<Vec<u8>> {
    let conn = sidecar.connection();
    if !conn.online || conn.port == 0 {
        return Response::builder()
            .status(StatusCode::SERVICE_UNAVAILABLE)
            .header("Content-Type", "text/plain; charset=utf-8")
            .body(b"UltraKB Sidecar is offline".to_vec())
            .expect("build offline response");
    }

    let uri = request.uri().to_string();
    let payload = fetch_upstream_asset(&uri, &conn.base_url, &conn.token);
    let status = StatusCode::from_u16(payload.status).unwrap_or(StatusCode::BAD_GATEWAY);

    Response::builder()
        .status(status)
        .header("Content-Type", payload.content_type)
        .header("Cache-Control", "no-store")
        .body(payload.body)
        .expect("build proxied asset response")
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::net::TcpListener;
    use std::thread;

    #[test]
    fn allowlist_accepts_known_asset_paths_and_preserves_query() {
        let url = resolve_upstream_url(
            "ultrakb-asset://localhost/api/v1/image?kb=demo&path=images/fig1.png",
            "http://127.0.0.1:9123",
        )
        .expect("allowed");
        assert_eq!(
            url,
            "http://127.0.0.1:9123/api/v1/image?kb=demo&path=images/fig1.png"
        );

        let graph = resolve_upstream_url(
            "ultrakb-asset://localhost/api/v1/graph/html?kb=demo",
            "http://127.0.0.1:9123",
        )
        .expect("graph allowed");
        assert_eq!(graph, "http://127.0.0.1:9123/api/v1/graph/html?kb=demo");
    }

    #[test]
    fn allowlist_rejects_disallowed_routes_and_traversal() {
        let forbidden = resolve_upstream_url(
            "ultrakb-asset://localhost/api/v1/config",
            "http://127.0.0.1:9123",
        );
        assert_eq!(forbidden.unwrap_err().0, 403);

        let traversal = resolve_upstream_url(
            "ultrakb-asset://localhost/api/v1/image/../config",
            "http://127.0.0.1:9123",
        );
        assert!(traversal.is_err());
    }

    #[test]
    fn proxy_injects_bearer_token_and_forwards_binary_body() {
        let listener = TcpListener::bind("127.0.0.1:0").expect("bind");
        let port = listener.local_addr().unwrap().port();
        let token = "proxy-secret-token".to_string();

        let server = thread::spawn(move || {
            let (mut stream, _) = listener.accept().expect("accept");
            let mut buf = [0u8; 4096];
            let n = stream.read(&mut buf).expect("read");
            let req = String::from_utf8_lossy(&buf[..n]);
            assert!(req.starts_with("GET /api/v1/image?kb=main&path=a.png "));
            assert!(req
                .to_lowercase()
                .contains("authorization: bearer proxy-secret-token"));
            let body = b"\x89PNG\r\n\x1a\n";
            let header = format!(
                "HTTP/1.1 200 OK\r\nContent-Type: image/png\r\nContent-Length: {}\r\n\r\n",
                body.len()
            );
            stream.write_all(header.as_bytes()).unwrap();
            stream.write_all(body).unwrap();
        });

        let res = fetch_upstream_asset(
            "ultrakb-asset://localhost/api/v1/image?kb=main&path=a.png",
            &format!("http://127.0.0.1:{port}"),
            &token,
        );
        assert_eq!(res.status, 200);
        assert_eq!(res.content_type, "image/png");
        assert_eq!(res.body, b"\x89PNG\r\n\x1a\n");
        server.join().unwrap();
    }
}
