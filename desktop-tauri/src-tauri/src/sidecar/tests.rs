use super::*;
use std::io::{Read, Write};
use std::net::TcpListener;
use std::sync::mpsc;

#[test]
fn concurrent_restarts_serialize_launch_and_cannot_start_after_shutdown() {
    let manager = SidecarManager::new_deferred();
    let (entered, first_entered) = mpsc::channel();
    let (release, first_release) = mpsc::channel();
    let first_manager = manager.clone();
    let first = thread::spawn(move || {
        first_manager.restart_with(|_| {
            entered.send(()).unwrap();
            first_release.recv().unwrap();
            offline_test_process(1)
        });
    });
    first_entered.recv().unwrap();

    let (ready, second_ready) = mpsc::channel();
    let (entered, second_entered) = mpsc::channel();
    let second_manager = manager.clone();
    let second = thread::spawn(move || {
        ready.send(()).unwrap();
        second_manager.restart_with(|_| {
            entered.send(()).unwrap();
            offline_test_process(2)
        });
    });
    second_ready.recv().unwrap();
    let overlapped = second_entered.recv_timeout(Duration::from_millis(50)).is_ok();
    assert!(!manager.connection().online);
    release.send(()).unwrap();
    first.join().unwrap();
    second.join().unwrap();
    assert!(!overlapped);
    assert_eq!(manager.connection().pid, 2);

    manager.shutdown();
    manager.restart_with(|_| panic!("shutdown must fence later launches"));
}

fn offline_test_process(pid: u32) -> ManagedSidecar {
    let manager = SidecarManager::new_deferred();
    let mut connection = manager.connection();
    connection.pid = pid;
    ManagedSidecar {
        connection,
        child: None,
        handshake_path: None,
        resource_dir: None,
        #[cfg(windows)]
        _job_guard: None,
    }
}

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
fn sidecar_resolution_uses_the_packaged_resource_path() {
    let root = make_temp_dir("packaged-sidecar");
    let sidecar = root.join("resources").join("sidecar");
    fs::create_dir_all(&sidecar).unwrap();
    for (windows, binary) in [(false, "UltraKBDaemon"), (true, "UltraKBDaemon.exe")] {
        let bundled = sidecar.join(binary);
        fs::write(&bundled, b"stub").unwrap();
        let (program, args) = resolve_sidecar_command(None, Some(&root), None, windows);
        assert_eq!(program, bundled.to_string_lossy());
        assert!(args.is_empty());
    }
    let _ = fs::remove_dir_all(&root);
}

#[cfg(target_os = "linux")]
#[test]
fn sidecar_resolution_uses_the_appimage_runtime_path() {
    let root = make_temp_dir("resolve-appimage");
    let resources = root.join("usr/lib/UltraKB");
    fs::create_dir_all(&resources).unwrap();
    let daemon = root.join("usr/libexec/ultrakb/sidecar/UltraKBDaemon");
    fs::create_dir_all(daemon.parent().unwrap()).unwrap();
    fs::write(&daemon, b"frozen daemon").unwrap();
    let (program, args) = resolve_sidecar_command(None, Some(&resources), None, false);
    assert_eq!(PathBuf::from(program), daemon);
    assert!(args.is_empty());
    let _ = fs::remove_dir_all(root);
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
