//! Local Python Sidecar daemon lifecycle manager.
//!
//! Responsibilities:
//! - Generates a 256-bit cryptographically random `ULTRAKB_API_TOKEN` via OS CSPRNG
//!   and passes it strictly through process environment variables (never CLI args).
//! - Launches `ultrakb-daemon --port 0 --host 127.0.0.1 --handshake-file <tmp> --parent-pid <pid>`
//!   (or connects directly to an existing dev backend via `ULTRAKB_DEV_PORT` / overrides binary
//!   via `ULTRAKB_SIDECAR_CMD`).
//! - Polls the handshake JSON `{port, pid, version}` and probes `GET /api/v1/health`.
//! - Attaches a Windows Job Object (`KILL_ON_JOB_CLOSE`) on Windows builds.
//! - Calls `POST /api/v1/runtime/shutdown` before terminating on application exit.

use rand::rngs::OsRng;
use rand::RngCore;
use serde::{Deserialize, Serialize};
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

const HANDSHAKE_TIMEOUT: Duration = Duration::from_secs(20);
const HEALTH_TIMEOUT: Duration = Duration::from_secs(15);
const POLL_INTERVAL: Duration = Duration::from_millis(100);
const SHUTDOWN_WAIT: Duration = Duration::from_secs(5);

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct HandshakePayload {
    pub port: u16,
    pub pid: u32,
    pub version: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub struct SidecarConnection {
    pub base_url: String,
    pub token: String,
    pub port: u16,
    pub pid: u32,
    pub version: String,
    pub dev_mode: bool,
    pub online: bool,
    pub status_message: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SidecarLaunchSpec {
    pub program: String,
    pub args: Vec<String>,
    pub handshake_path: PathBuf,
    pub token: String,
}

/// Generate a 256-bit CSPRNG API token formatted as 64 lowercase hexadecimal chars.
pub fn generate_api_token() -> String {
    let mut bytes = [0u8; 32];
    OsRng.fill_bytes(&mut bytes);
    let mut hex = String::with_capacity(64);
    for b in bytes {
        use std::fmt::Write;
        let _ = write!(&mut hex, "{b:02x}");
    }
    hex
}

/// Build the sidecar command specification.
/// The bearer token is NEVER placed in `args`; it is injected only via environment variable.
pub fn build_launch_spec(
    override_cmd: Option<&str>,
    handshake_path: PathBuf,
    parent_pid: u32,
    token: String,
) -> SidecarLaunchSpec {
    let (program, mut prefix_args) = match override_cmd.map(str::trim).filter(|s| !s.is_empty()) {
        Some(raw) => {
            let parts: Vec<String> = raw.split_whitespace().map(str::to_string).collect();
            let prog = parts[0].clone();
            let rest = parts.into_iter().skip(1).collect::<Vec<_>>();
            (prog, rest)
        }
        None => ("ultrakb-daemon".to_string(), Vec::new()),
    };

    prefix_args.extend([
        "--port".to_string(),
        "0".to_string(),
        "--host".to_string(),
        "127.0.0.1".to_string(),
        "--handshake-file".to_string(),
        handshake_path.to_string_lossy().to_string(),
        "--parent-pid".to_string(),
        parent_pid.to_string(),
    ]);

    SidecarLaunchSpec {
        program,
        args: prefix_args,
        handshake_path,
        token,
    }
}

/// Parse handshake JSON emitted by `ultrakb-daemon`.
pub fn parse_handshake_json(raw: &str) -> Result<HandshakePayload, String> {
    let payload: HandshakePayload =
        serde_json::from_str(raw).map_err(|e| format!("Invalid handshake JSON: {e}"))?;
    if payload.port == 0 {
        return Err("Handshake reported port 0".to_string());
    }
    Ok(payload)
}

fn poll_handshake_file(
    path: &Path,
    child: &mut Child,
    timeout: Duration,
) -> Result<HandshakePayload, String> {
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if let Ok(Some(status)) = child.try_wait() {
            return Err(format!(
                "Sidecar process exited prematurely before handshake (status: {status})"
            ));
        }
        if let Ok(raw) = fs::read_to_string(path) {
            let trimmed = raw.trim();
            if !trimmed.is_empty() {
                if let Ok(payload) = parse_handshake_json(trimmed) {
                    return Ok(payload);
                }
            }
        }
        thread::sleep(POLL_INTERVAL);
    }
    Err(format!(
        "Timed out waiting for sidecar handshake file at {}",
        path.display()
    ))
}

/// Probe `GET /api/v1/health` with Bearer authentication until healthy or timeout expires.
pub fn wait_for_health(base_url: &str, token: &str, timeout: Duration) -> Result<(), String> {
    let url = format!("{}/api/v1/health", base_url.trim_end_matches('/'));
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(2))
        .timeout_read(Duration::from_secs(2))
        .build();
    let deadline = Instant::now() + timeout;
    let mut last_err = String::from("health probe not started");

    while Instant::now() < deadline {
        match agent
            .get(&url)
            .set("Authorization", &format!("Bearer {token}"))
            .call()
        {
            Ok(resp) if (200..300).contains(&resp.status()) => return Ok(()),
            Ok(resp) => {
                last_err = format!("HTTP {}", resp.status());
            }
            Err(err) => {
                last_err = err.to_string();
            }
        }
        thread::sleep(POLL_INTERVAL);
    }
    Err(format!("Sidecar health check failed ({url}): {last_err}"))
}

/// Request graceful shutdown via `POST /api/v1/runtime/shutdown`.
pub fn request_graceful_shutdown(base_url: &str, token: &str) -> Result<(), String> {
    let url = format!("{}/api/v1/runtime/shutdown", base_url.trim_end_matches('/'));
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(2))
        .timeout_read(Duration::from_secs(3))
        .build();

    agent
        .post(&url)
        .set("Authorization", &format!("Bearer {token}"))
        .set("Content-Type", "application/json")
        .send_json(serde_json::json!({ "mode": "stop" }))
        .map(|_| ())
        .map_err(|e| format!("Graceful shutdown request failed: {e}"))
}

#[cfg(windows)]
struct WindowsJobGuard {
    handle: windows_sys::Win32::Foundation::HANDLE,
}

#[cfg(windows)]
unsafe impl Send for WindowsJobGuard {}

#[cfg(windows)]
impl WindowsJobGuard {
    fn attach_child(child: &Child) -> Option<Self> {
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::System::JobObjects::{
            AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
            SetInformationJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
        };

        unsafe {
            let job = CreateJobObjectW(std::ptr::null(), std::ptr::null());
            if job.is_null() {
                return None;
            }
            let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            let ok = SetInformationJobObject(
                job,
                JobObjectExtendedLimitInformation,
                &info as *const _ as *const std::ffi::c_void,
                std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            );
            if ok == 0 {
                windows_sys::Win32::Foundation::CloseHandle(job);
                return None;
            }
            let proc_handle = child.as_raw_handle() as windows_sys::Win32::Foundation::HANDLE;
            if AssignProcessToJobObject(job, proc_handle) == 0 {
                windows_sys::Win32::Foundation::CloseHandle(job);
                return None;
            }
            Some(Self { handle: job })
        }
    }
}

#[cfg(windows)]
impl Drop for WindowsJobGuard {
    fn drop(&mut self) {
        unsafe {
            windows_sys::Win32::Foundation::CloseHandle(self.handle);
        }
    }
}

struct ManagedSidecar {
    connection: SidecarConnection,
    child: Option<Child>,
    handshake_path: Option<PathBuf>,
    #[cfg(windows)]
    _job_guard: Option<WindowsJobGuard>,
}

/// Thread-safe handle managed by Tauri state.
#[derive(Clone)]
pub struct SidecarManager {
    inner: Arc<Mutex<ManagedSidecar>>,
}

impl SidecarManager {
    /// Start or attach to the Sidecar backend.
    /// Never panics even if `ultrakb-daemon` is unavailable in a dev environment;
    /// instead records `online = false` and an actionable `status_message` so the UI
    /// can surface offline guidance and a retry/restart button.
    pub fn start_or_attach() -> Self {
        let managed = Self::launch_internal();
        Self {
            inner: Arc::new(Mutex::new(managed)),
        }
    }

    fn launch_internal() -> ManagedSidecar {
        // Dev mode shortcut: direct attach to a running local backend via ULTRAKB_DEV_PORT.
        if let Ok(port_str) = env::var("ULTRAKB_DEV_PORT") {
            if let Ok(port) = port_str.trim().parse::<u16>() {
                if port > 0 {
                    let token = env::var("ULTRAKB_DEV_TOKEN")
                        .ok()
                        .filter(|s| !s.trim().is_empty())
                        .unwrap_or_else(generate_api_token);
                    let base_url = format!("http://127.0.0.1:{port}");
                    let health = wait_for_health(&base_url, &token, Duration::from_secs(3));
                    return ManagedSidecar {
                        connection: SidecarConnection {
                            base_url,
                            token,
                            port,
                            pid: 0,
                            version: "dev-attached".to_string(),
                            dev_mode: true,
                            online: health.is_ok(),
                            status_message: health.err(),
                        },
                        child: None,
                        handshake_path: None,
                        #[cfg(windows)]
                        _job_guard: None,
                    };
                }
            }
        }

        let token = generate_api_token();
        let parent_pid = std::process::id();
        let handshake_path = env::temp_dir().join(format!(
            "ultrakb-sidecar-handshake-{parent_pid}-{}.json",
            &token[..12]
        ));
        let _ = fs::remove_file(&handshake_path);

        let override_cmd = env::var("ULTRAKB_SIDECAR_CMD").ok();
        let spec = build_launch_spec(
            override_cmd.as_deref(),
            handshake_path.clone(),
            parent_pid,
            token.clone(),
        );

        let mut command = Command::new(&spec.program);
        command
            .args(&spec.args)
            .env("ULTRAKB_API_TOKEN", &spec.token)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::inherit());

        let mut child = match command.spawn() {
            Ok(c) => c,
            Err(err) => {
                return ManagedSidecar {
                    connection: SidecarConnection {
                        base_url: "http://127.0.0.1:0".to_string(),
                        token,
                        port: 0,
                        pid: 0,
                        version: "offline".to_string(),
                        dev_mode: override_cmd.is_some(),
                        online: false,
                        status_message: Some(format!(
                            "无法启动本地 Sidecar ({}): {err}。开发模式下可设置 ULTRAKB_DEV_PORT 或 ULTRAKB_SIDECAR_CMD。",
                            spec.program
                        )),
                    },
                    child: None,
                    handshake_path: None,
                    #[cfg(windows)]
                    _job_guard: None,
                };
            }
        };

        #[cfg(windows)]
        let job_guard = WindowsJobGuard::attach_child(&child);

        match poll_handshake_file(&handshake_path, &mut child, HANDSHAKE_TIMEOUT) {
            Ok(handshake) => {
                let base_url = format!("http://127.0.0.1:{}", handshake.port);
                let health = wait_for_health(&base_url, &token, HEALTH_TIMEOUT);
                let _ = fs::remove_file(&handshake_path);
                ManagedSidecar {
                    connection: SidecarConnection {
                        base_url,
                        token,
                        port: handshake.port,
                        pid: handshake.pid,
                        version: handshake.version,
                        dev_mode: override_cmd.is_some(),
                        online: health.is_ok(),
                        status_message: health.err(),
                    },
                    child: Some(child),
                    handshake_path: Some(handshake_path),
                    #[cfg(windows)]
                    _job_guard: job_guard,
                }
            }
            Err(err) => {
                let _ = child.kill();
                let _ = child.wait();
                let _ = fs::remove_file(&handshake_path);
                ManagedSidecar {
                    connection: SidecarConnection {
                        base_url: "http://127.0.0.1:0".to_string(),
                        token,
                        port: 0,
                        pid: 0,
                        version: "offline".to_string(),
                        dev_mode: override_cmd.is_some(),
                        online: false,
                        status_message: Some(err),
                    },
                    child: None,
                    handshake_path: None,
                    #[cfg(windows)]
                    _job_guard: None,
                }
            }
        }
    }

    pub fn connection(&self) -> SidecarConnection {
        self.inner
            .lock()
            .expect("sidecar mutex poisoned")
            .connection
            .clone()
    }

    pub fn restart(&self) -> SidecarConnection {
        self.shutdown();
        let next = Self::launch_internal();
        let conn = next.connection.clone();
        let mut guard = self.inner.lock().expect("sidecar mutex poisoned");
        *guard = next;
        conn
    }

    pub fn shutdown(&self) {
        let mut guard = self.inner.lock().expect("sidecar mutex poisoned");
        if guard.connection.online && !guard.connection.dev_mode && guard.connection.port > 0 {
            let _ = request_graceful_shutdown(&guard.connection.base_url, &guard.connection.token);
        }
        if let Some(mut child) = guard.child.take() {
            let deadline = Instant::now() + SHUTDOWN_WAIT;
            loop {
                if let Ok(Some(_)) = child.try_wait() {
                    break;
                }
                if Instant::now() >= deadline {
                    let _ = child.kill();
                    let _ = child.wait();
                    break;
                }
                thread::sleep(Duration::from_millis(50));
            }
        }
        if let Some(path) = guard.handshake_path.take() {
            let _ = fs::remove_file(path);
        }
        guard.connection.online = false;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::net::TcpListener;

    #[test]
    fn token_is_256_bit_hex_and_unique() {
        let t1 = generate_api_token();
        let t2 = generate_api_token();
        assert_eq!(t1.len(), 64);
        assert!(t1.chars().all(|c| c.is_ascii_hexdigit()));
        assert_ne!(t1, t2);
    }

    #[test]
    fn launch_spec_never_puts_token_in_cli_args() {
        let token = generate_api_token();
        let spec = build_launch_spec(
            None,
            PathBuf::from("/tmp/hs.json"),
            4242,
            token.clone(),
        );
        assert_eq!(spec.program, "ultrakb-daemon");
        assert!(spec.args.contains(&"--port".to_string()));
        assert!(spec.args.contains(&"0".to_string()));
        assert!(spec.args.contains(&"--host".to_string()));
        assert!(spec.args.contains(&"127.0.0.1".to_string()));
        assert!(spec.args.contains(&"--handshake-file".to_string()));
        assert!(spec.args.contains(&"--parent-pid".to_string()));
        assert!(spec.args.contains(&"4242".to_string()));
        assert!(!spec.args.iter().any(|arg| arg.contains(&token)));
    }

    #[test]
    fn launch_spec_supports_dev_override_command() {
        let spec = build_launch_spec(
            Some("uv run ultrakb-daemon"),
            PathBuf::from("/tmp/hs.json"),
            99,
            "tok".to_string(),
        );
        assert_eq!(spec.program, "uv");
        assert_eq!(&spec.args[..2], &["run", "ultrakb-daemon"]);
    }

    #[test]
    fn handshake_parser_validates_port() {
        let ok = parse_handshake_json(r#"{"port":8765,"pid":1234,"version":"2.0.0"}"#)
            .expect("valid handshake");
        assert_eq!(ok.port, 8765);
        assert_eq!(ok.pid, 1234);
        assert_eq!(ok.version, "2.0.0");

        let zero = parse_handshake_json(r#"{"port":0,"pid":1234,"version":"2.0.0"}"#);
        assert!(zero.is_err());
    }

    #[test]
    fn health_and_shutdown_send_bearer_header() {
        let listener = TcpListener::bind("127.0.0.1:0").expect("bind loopback");
        let port = listener.local_addr().unwrap().port();
        let token = "secret-test-token-256bit".to_string();
        let expected_auth = format!("Authorization: Bearer {token}");

        let server = thread::spawn(move || {
            for _ in 0..2 {
                let (mut stream, _) = listener.accept().expect("accept");
                let mut buf = [0u8; 4096];
                let n = stream.read(&mut buf).expect("read");
                let req = String::from_utf8_lossy(&buf[..n]).to_string();
                assert!(
                    req.to_lowercase().contains(&expected_auth.to_lowercase()),
                    "missing bearer header in request: {req}"
                );
                let resp = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 15\r\n\r\n{\"status\":\"ok\"}";
                stream.write_all(resp.as_bytes()).expect("write");
            }
        });

        let base = format!("http://127.0.0.1:{port}");
        wait_for_health(&base, &token, Duration::from_secs(3)).expect("health ok");
        request_graceful_shutdown(&base, &token).expect("shutdown ok");
        server.join().expect("server thread");
    }
}
