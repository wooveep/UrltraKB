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
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

const HANDSHAKE_TIMEOUT: Duration = Duration::from_secs(20);
const HEALTH_TIMEOUT: Duration = Duration::from_secs(15);
const POLL_INTERVAL: Duration = Duration::from_millis(15);
const SHUTDOWN_WAIT: Duration = Duration::from_secs(5);
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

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
            res_dir.join("resources").join("sidecar").join(bin_name),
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
        // The AppImage keeps the frozen runtime outside linuxdeploy's usr/lib scan.
        #[cfg(target_os = "linux")]
        if let Some(lib_dir) = res_dir
            .parent()
            .filter(|path| !is_windows && path.ends_with("usr/lib"))
        {
            let candidate = lib_dir
                .with_file_name("libexec")
                .join("ultrakb/sidecar")
                .join(bin_name);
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
    stopping: impl Fn() -> bool,
) -> Result<HandshakePayload, String> {
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if stopping() {
            return Err("Sidecar startup cancelled".into());
        }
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
    wait_for_health_until(base_url, token, timeout, || false)
}

fn wait_for_health_until(
    base_url: &str,
    token: &str,
    timeout: Duration,
    stopping: impl Fn() -> bool,
) -> Result<(), String> {
    let url = format!("{}/api/v1/health", base_url.trim_end_matches('/'));
    let agent = ureq::AgentBuilder::new()
        .timeout_connect(Duration::from_secs(2))
        .timeout_read(Duration::from_secs(2))
        .build();
    let deadline = Instant::now() + timeout;
    let mut last_err = String::from("health probe not started");

    while Instant::now() < deadline {
        if stopping() {
            return Err("Sidecar startup cancelled".into());
        }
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
    lifecycle: Arc<Mutex<()>>,
    stopping: Arc<AtomicBool>,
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
            lifecycle: Arc::new(Mutex::new(())),
            stopping: Arc::new(AtomicBool::new(false)),
        }
    }

    /// Initialize a deferred manager with Tauri's resolved `resource_dir` and launch Sidecar.
    /// Returns the resulting `SidecarConnection` so callers can emit `sidecar://ready`.
    pub fn initialize(&self, resource_dir: Option<PathBuf>) -> SidecarConnection {
        self.restart_with(|_| self.launch_internal(resource_dir))
    }

    /// Start or attach to the Sidecar backend immediately (without Tauri `resource_dir`).
    /// Never panics even if `ultrakb-daemon` is unavailable in a dev environment;
    /// instead records `online = false` and an actionable `status_message` so the UI
    /// can surface offline guidance and a retry/restart button.
    pub fn start_or_attach() -> Self {
        let manager = Self::new_deferred();
        manager.initialize(None);
        manager
    }

    fn launch_internal(&self, resource_dir: Option<PathBuf>) -> ManagedSidecar {
        // Dev mode shortcut: direct attach to a running local backend via ULTRAKB_DEV_PORT.
        if let Ok(port_str) = env::var("ULTRAKB_DEV_PORT") {
            if let Ok(port) = port_str.trim().parse::<u16>() {
                if port > 0 {
                    let token = env::var("ULTRAKB_DEV_TOKEN")
                        .ok()
                        .filter(|s| !s.trim().is_empty())
                        .unwrap_or_else(generate_api_token);
                    let base_url = format!("http://127.0.0.1:{port}");
                    let health =
                        wait_for_health_until(&base_url, &token, Duration::from_secs(3), || {
                            self.is_stopping()
                        });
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
        let nonce = generate_api_token();
        let parent_pid = std::process::id();
        let handshake_path = env::temp_dir().join(format!(
            "ultrakb-sidecar-handshake-{parent_pid}-{}.json",
            &nonce[..12]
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
        #[cfg(windows)]
        command.creation_flags(CREATE_NO_WINDOW);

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

        let endpoint = poll_handshake_file(&handshake_path, &mut child, HANDSHAKE_TIMEOUT, || {
            self.is_stopping()
        })
        .and_then(|handshake| {
            let base_url = format!("http://127.0.0.1:{}", handshake.port);
            let health =
                wait_for_health_until(&base_url, &token, HEALTH_TIMEOUT, || self.is_stopping());
            if self.is_stopping() {
                return Err("Sidecar startup cancelled".into());
            }
            Ok((handshake, base_url, health))
        });
        match endpoint {
            Ok((handshake, base_url, health)) => {
                // Keep the non-secret endpoint metadata for the daemon's lifetime.
                // Normal shutdown removes the file from both sides.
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
        self.restart_with(|resource_dir| self.launch_internal(resource_dir))
    }

    fn restart_with(
        &self,
        launch: impl FnOnce(Option<PathBuf>) -> ManagedSidecar,
    ) -> SidecarConnection {
        let _lifecycle = self
            .lifecycle
            .lock()
            .expect("sidecar lifecycle mutex poisoned");
        if self.is_stopping() {
            return self.connection();
        }
        let resource_dir = {
            let guard = self.inner.lock().expect("sidecar mutex poisoned");
            guard.resource_dir.clone()
        };
        self.stop_managed();
        if self.is_stopping() {
            return self.connection();
        }
        self.install(launch(resource_dir))
    }

    fn install(&self, next: ManagedSidecar) -> SidecarConnection {
        let conn = next.connection.clone();
        let mut guard = self.inner.lock().expect("sidecar mutex poisoned");
        *guard = next;
        conn
    }

    fn is_stopping(&self) -> bool {
        self.stopping.load(Ordering::Acquire)
    }

    pub(crate) fn request_shutdown(&self) {
        self.stopping.store(true, Ordering::Release);
    }

    pub fn shutdown(&self) {
        self.request_shutdown();
        let _lifecycle = self
            .lifecycle
            .lock()
            .expect("sidecar lifecycle mutex poisoned");
        self.stop_managed();
    }

    // Called only while holding the lifecycle mutex. Connection reads can proceed
    // while the previous child shuts down.
    fn stop_managed(&self) {
        let mut managed = {
            let mut guard = self.inner.lock().expect("sidecar mutex poisoned");
            let stopped = ManagedSidecar {
                connection: guard.connection.clone(),
                child: guard.child.take(),
                handshake_path: guard.handshake_path.take(),
                resource_dir: None,
                #[cfg(windows)]
                _job_guard: guard._job_guard.take(),
            };
            guard.connection.online = false;
            stopped
        };
        let connection = &managed.connection;
        if managed.child.is_some() && connection.online && connection.port > 0 {
            let _ = request_graceful_shutdown(&connection.base_url, &connection.token);
        }
        if let Some(mut child) = managed.child.take() {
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
        if let Some(path) = managed.handshake_path.take() {
            let _ = fs::remove_file(path);
        }
    }
}

#[cfg(test)]
mod tests;
