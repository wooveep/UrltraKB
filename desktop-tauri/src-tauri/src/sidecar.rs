//! Local Python Sidecar daemon lifecycle manager.
//!
//! Responsibilities:
//! - Generates a 256-bit cryptographically random `ULTRAKB_API_TOKEN` via OS CSPRNG
//!   and passes it strictly through process environment variables (never CLI args).
//! - Resolves the Sidecar binary with strict priority:
//!   1. `ULTRAKB_SIDECAR_CMD` environment override
//!   2. Bundled `UltraKBDaemon` (`UltraKBDaemon.exe` on Windows) inside Tauri `resource_dir()`
//!   3. Local dev virtualenv relative path `.venv/bin/ultrakb-daemon` (or `.venv\Scripts\ultrakb-daemon.exe`)
//!   4. `"ultrakb-daemon"` on `PATH`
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
const POLL_INTERVAL: Duration = Duration::from_millis(15);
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

/// Resolve the Sidecar executable and prefix arguments using the 4-tier priority order:
/// 1. `ULTRAKB_SIDECAR_CMD` override
/// 2. Bundled `UltraKBDaemon` / `UltraKBDaemon.exe` inside Tauri `resource_dir()`
/// 3. Local dev `.venv/bin/ultrakb-daemon` (or `.venv\Scripts\ultrakb-daemon.exe` on Windows)
/// 4. `"ultrakb-daemon"` on `PATH`
pub fn resolve_sidecar_command(
    override_cmd: Option<&str>,
    resource_dir: Option<&Path>,
    cwd: Option<&Path>,
    is_windows: bool,
) -> (String, Vec<String>) {
    // 1. Explicit environment override
    if let Some(raw) = override_cmd.map(str::trim).filter(|s| !s.is_empty()) {
        let parts: Vec<String> = raw.split_whitespace().map(str::to_string).collect();
        let prog = parts[0].clone();
        let rest = parts.into_iter().skip(1).collect::<Vec<_>>();
        return (prog, rest);
    }

    // 2. Bundled Sidecar inside Tauri resource_dir()
    if let Some(res_dir) = resource_dir {
        let bin_name = if is_windows {
            "UltraKBDaemon.exe"
        } else {
            "UltraKBDaemon"
        };
        let bundled_candidates = [
            res_dir.join(bin_name),
            res_dir.join("UltraKBDaemon").join(bin_name),
            res_dir.join("resources").join(bin_name),
            res_dir.join("resources").join("UltraKBDaemon").join(bin_name),
        ];
        for candidate in bundled_candidates {
            if candidate.is_file() {
                return (candidate.to_string_lossy().to_string(), Vec::new());
            }
        }
    }

    // 3. Local development virtualenv relative path (cwd, parent, or grandparent)
    if let Some(start_dir) = cwd {
        let rel_candidates: &[&[&str]] = if is_windows {
            &[
                &[".venv", "Scripts", "ultrakb-daemon.exe"],
                &[".venv", "bin", "ultrakb-daemon"],
            ]
        } else {
            &[&[".venv", "bin", "ultrakb-daemon"]]
        };

        let mut dir_opt = Some(start_dir);
        for _ in 0..5 {
            let Some(dir) = dir_opt else { break };
            for parts in rel_candidates {
                let mut candidate = dir.to_path_buf();
                for part in *parts {
                    candidate.push(part);
                }
                if candidate.is_file() {
                    return (candidate.to_string_lossy().to_string(), Vec::new());
                }
            }
            dir_opt = dir.parent();
        }
    }

    // 4. Fallback to PATH lookup
    ("ultrakb-daemon".to_string(), Vec::new())
}

/// Build the sidecar command specification with explicit resolution context.
/// The bearer token is NEVER placed in `args`; it is injected only via environment variable.
pub fn build_launch_spec_with_context(
    override_cmd: Option<&str>,
    resource_dir: Option<&Path>,
    cwd: Option<&Path>,
    is_windows: bool,
    handshake_path: PathBuf,
    parent_pid: u32,
    token: String,
) -> SidecarLaunchSpec {
    let (program, mut prefix_args) =
        resolve_sidecar_command(override_cmd, resource_dir, cwd, is_windows);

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

/// Build the sidecar command specification without resource/cwd context (uses PATH fallback).
/// The bearer token is NEVER placed in `args`; it is injected only via environment variable.
pub fn build_launch_spec(
    override_cmd: Option<&str>,
    handshake_path: PathBuf,
    parent_pid: u32,
    token: String,
) -> SidecarLaunchSpec {
    build_launch_spec_with_context(
        override_cmd,
        None,
        None,
        cfg!(windows),
        handshake_path,
        parent_pid,
        token,
    )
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
    resource_dir: Option<PathBuf>,
    #[cfg(windows)]
    _job_guard: Option<WindowsJobGuard>,
}

/// Thread-safe handle managed by Tauri state.
#[derive(Clone)]
pub struct SidecarManager {
    inner: Arc<Mutex<ManagedSidecar>>,
}

impl SidecarManager {
    /// Create an unstarted manager handle so Tauri `.setup()` can supply `resource_dir()`
    /// before starting the Sidecar while custom URI protocols already hold a handle clone.
    pub fn new_deferred() -> Self {
        Self {
            inner: Arc::new(Mutex::new(ManagedSidecar {
                connection: SidecarConnection {
                    base_url: "http://127.0.0.1:0".to_string(),
                    token: String::new(),
                    port: 0,
                    pid: 0,
                    version: "initializing".to_string(),
                    dev_mode: false,
                    online: false,
                    status_message: Some("Sidecar 正在初始化...".to_string()),
                },
                child: None,
                handshake_path: None,
                resource_dir: None,
                #[cfg(windows)]
                _job_guard: None,
            })),
        }
    }

    /// Initialize a deferred manager with Tauri's resolved `resource_dir` and launch Sidecar.
    /// Returns the resulting `SidecarConnection` so callers can emit `sidecar://ready`.
    pub fn initialize(&self, resource_dir: Option<PathBuf>) -> SidecarConnection {
        let managed = Self::launch_internal(resource_dir);
        let conn = managed.connection.clone();
        let mut guard = self.inner.lock().expect("sidecar mutex poisoned");
        *guard = managed;
        conn
    }

    /// Start or attach to the Sidecar backend immediately (without Tauri `resource_dir`).
    /// Never panics even if `ultrakb-daemon` is unavailable in a dev environment;
    /// instead records `online = false` and an actionable `status_message` so the UI
    /// can surface offline guidance and a retry/restart button.
    pub fn start_or_attach() -> Self {
        let managed = Self::launch_internal(None);
        Self {
            inner: Arc::new(Mutex::new(managed)),
        }
    }

    fn launch_internal(resource_dir: Option<PathBuf>) -> ManagedSidecar {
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
                        resource_dir,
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
        let cwd = env::current_dir().ok();
        let spec = build_launch_spec_with_context(
            override_cmd.as_deref(),
            resource_dir.as_deref(),
            cwd.as_deref(),
            cfg!(windows),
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
                    resource_dir,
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
                    resource_dir,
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
                    resource_dir,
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
        let resource_dir = {
            let guard = self.inner.lock().expect("sidecar mutex poisoned");
            guard.resource_dir.clone()
        };
        self.shutdown();
        let next = Self::launch_internal(resource_dir);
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

    fn make_temp_dir(label: &str) -> PathBuf {
        let dir = env::temp_dir().join(format!(
            "ultrakb-sidecar-test-{label}-{}-{}",
            std::process::id(),
            &generate_api_token()[..10]
        ));
        fs::create_dir_all(&dir).expect("create temp test dir");
        dir
    }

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
    fn sidecar_resolution_priority_order_is_enforced() {
        let root = make_temp_dir("priority");
        let res_dir = root.join("bundle_resources");
        let repo_dir = root.join("repo");
        let sub_dir = repo_dir.join("desktop-tauri");
        fs::create_dir_all(&res_dir).unwrap();
        fs::create_dir_all(repo_dir.join(".venv").join("bin")).unwrap();
        fs::create_dir_all(&sub_dir).unwrap();

        let bundled_unix = res_dir.join("UltraKBDaemon");
        let venv_unix = repo_dir.join(".venv").join("bin").join("ultrakb-daemon");
        fs::write(&bundled_unix, b"stub").unwrap();
        fs::write(&venv_unix, b"stub").unwrap();

        // Priority 1: ULTRAKB_SIDECAR_CMD overrides bundled resource and .venv
        let (prog, args) = resolve_sidecar_command(
            Some("python3 -m ultrakb.daemon"),
            Some(&res_dir),
            Some(&sub_dir),
            false,
        );
        assert_eq!(prog, "python3");
        assert_eq!(args, vec!["-m", "ultrakb.daemon"]);

        // Priority 2: bundled resource_dir/UltraKBDaemon beats .venv
        let (prog, args) = resolve_sidecar_command(None, Some(&res_dir), Some(&sub_dir), false);
        assert_eq!(prog, bundled_unix.to_string_lossy());
        assert!(args.is_empty());

        // Priority 3: local dev .venv/bin/ultrakb-daemon beats PATH fallback
        let empty_res = root.join("empty_res");
        fs::create_dir_all(&empty_res).unwrap();
        let (prog, args) = resolve_sidecar_command(None, Some(&empty_res), Some(&sub_dir), false);
        assert_eq!(prog, venv_unix.to_string_lossy());
        assert!(args.is_empty());

        // Priority 4: PATH fallback when neither override, resource_dir, nor .venv exists
        let empty_cwd = root.join("empty_cwd");
        fs::create_dir_all(&empty_cwd).unwrap();
        let (prog, args) =
            resolve_sidecar_command(None, Some(&empty_res), Some(&empty_cwd), false);
        assert_eq!(prog, "ultrakb-daemon");
        assert!(args.is_empty());

        let _ = fs::remove_dir_all(&root);
    }

    #[test]
    fn sidecar_resolution_supports_windows_exe_and_onedir_layout() {
        let root = make_temp_dir("win-onedir");
        let res_dir = root.join("resources_root");
        let onedir = res_dir.join("UltraKBDaemon");
        fs::create_dir_all(&onedir).unwrap();

        let bundled_win = onedir.join("UltraKBDaemon.exe");
        fs::write(&bundled_win, b"stub").unwrap();

        let (prog, args) = resolve_sidecar_command(None, Some(&res_dir), None, true);
        assert_eq!(prog, bundled_win.to_string_lossy());
        assert!(args.is_empty());

        // Non-Windows lookup should not pick .exe
        let (prog_unix, _) = resolve_sidecar_command(None, Some(&res_dir), None, false);
        assert_eq!(prog_unix, "ultrakb-daemon");

        let _ = fs::remove_dir_all(&root);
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

    #[test]
    fn poll_interval_is_low_latency_and_deferred_starts_initializing() {
        assert_eq!(POLL_INTERVAL, Duration::from_millis(15));
        let deferred = SidecarManager::new_deferred();
        let conn = deferred.connection();
        assert!(!conn.online);
        assert_eq!(conn.version, "initializing");
        assert_eq!(conn.port, 0);
    }
}
