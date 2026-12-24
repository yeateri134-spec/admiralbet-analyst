//! AdmiralBet Analyst desktop shell.
//!
//! Responsibilities:
//! * start the packaged Python backend (sidecar) on a free loopback port, with a random per-launch token
//!   passed through the environment (never the command line);
//! * show a loading screen, wait for the backend health check, then load the UI served by the backend;
//! * inject the token into the UI with an initialization script (never in a URL, never on disk);
//! * keep the UI on 127.0.0.1 only (navigation guard); external links open in the system browser;
//! * stop the backend when the app exits (and the backend also exits when our stdin pipe closes);
//! * recover: "Retry" restarts the backend; logs go to <app data>/logs.
//! * update itself after a click (updates.rs): signed installer from the project's public releases, backup first;
//! * with --background-cycle (Windows Task Scheduler, only if the user turned it on): run the engine once without a
//!   window or web server, show its notifications, exit.
//!
//! The app is read-only towards bookmakers: no command here places bets or touches money.

use std::fs::{self, File, OpenOptions};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::{AppHandle, Manager, RunEvent, Url, WebviewUrl, WebviewWindowBuilder};
use tauri_plugin_notification::NotificationExt;
use tauri_plugin_opener::OpenerExt;

mod updates;

const HEALTH_TIMEOUT: Duration = Duration::from_secs(180);

struct Backend {
    child: Mutex<Option<Child>>,
    port: Mutex<u16>,
    token: String,
}

/// Last message for the loading screen. A start-up error can happen before the loading screen has loaded its
/// script, and a message evaluated into a page that is not ready is lost; the page asks for this state as soon
/// as it is ready (command `splash_state`), so the error is always shown.
#[derive(Default)]
struct Splash {
    status: Mutex<Option<String>>,
    error: Mutex<Option<String>>,
}

fn new_token() -> String {
    let bytes: [u8; 32] = rand::random();
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn free_port() -> std::io::Result<u16> {
    Ok(TcpListener::bind("127.0.0.1:0")?.local_addr()?.port())
}

fn data_dir(app: &AppHandle) -> PathBuf {
    app.path()
        .app_data_dir()
        .unwrap_or_else(|_| std::env::temp_dir().join("AdmiralBetAnalyst"))
}

fn log_line(app: &AppHandle, msg: &str) {
    let dir = data_dir(app).join("logs");
    let _ = fs::create_dir_all(&dir);
    if let Ok(mut f) = OpenOptions::new().create(true).append(true).open(dir.join("desktop.log")) {
        let ts = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0);
        let _ = writeln!(f, "{ts} {msg}");
    }
}

/// Raw HTTP GET to the health endpoint (no HTTP client dependency needed).
fn health_ok(port: u16) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let Ok(mut s) = TcpStream::connect_timeout(&addr, Duration::from_millis(500)) else {
        return false;
    };
    let _ = s.set_read_timeout(Some(Duration::from_secs(3)));
    let req = format!("GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n");
    if s.write_all(req.as_bytes()).is_err() {
        return false;
    }
    let mut buf = String::new();
    let _ = s.read_to_string(&mut buf);
    buf.starts_with("HTTP/1.1 200") && buf.contains("\"ok\":true")
}

fn backend_command(app: &AppHandle) -> Result<Command, String> {
    // Development: ABA_DEV_BACKEND=<path to repo/backend> runs the Python sources directly.
    // An empty value counts as unset.
    if let Some(dir) = std::env::var("ABA_DEV_BACKEND").ok().filter(|d| !d.trim().is_empty()) {
        let python = std::env::var("ABA_PYTHON")
            .ok()
            .filter(|p| !p.trim().is_empty())
            .unwrap_or_else(|| "python3".into());
        let mut c = Command::new(python);
        c.arg(PathBuf::from(&dir).join("aba_backend.py")).current_dir(&dir);
        return Ok(c);
    }
    let res = app.path().resource_dir().map_err(|e| e.to_string())?;
    let exe = if cfg!(windows) { "aba-backend.exe" } else { "aba-backend" };
    let path = res.join("backend").join(exe);
    if !path.exists() {
        return Err(format!("Backend executable not found: {}", path.display()));
    }
    let mut c = Command::new(&path);
    c.current_dir(res.join("backend"));
    Ok(c)
}

fn stop_backend(app: &AppHandle) {
    let state = app.state::<Backend>();
    let mut guard = state.child.lock().unwrap();
    if let Some(mut child) = guard.take() {
        // Closing stdin asks the backend to shut down cleanly; kill as a fallback.
        drop(child.stdin.take());
        let deadline = Instant::now() + Duration::from_secs(4);
        while Instant::now() < deadline {
            if let Ok(Some(_)) = child.try_wait() {
                log_line(app, "backend stopped");
                return;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
        let _ = child.kill();
        let _ = child.wait();
        log_line(app, "backend killed after timeout");
    }
}

fn start_backend(app: &AppHandle) -> Result<u16, String> {
    stop_backend(app);
    let state = app.state::<Backend>();
    let data = data_dir(app);
    let logs = data.join("logs");
    fs::create_dir_all(&logs).map_err(|e| e.to_string())?;
    let port = free_port().map_err(|e| e.to_string())?;
    let out = File::create(logs.join("backend-stdout.log")).map_err(|e| e.to_string())?;
    let err = File::create(logs.join("backend-stderr.log")).map_err(|e| e.to_string())?;
    let mut cmd = backend_command(app)?;
    cmd.arg("--port")
        .arg(port.to_string())
        .arg("--data-dir")
        .arg(&data)
        .env("ABA_API_TOKEN", &state.token)
        .env("ABA_DESKTOP_EXE", std::env::current_exe().unwrap_or_default())
        .stdin(Stdio::piped())
        .stdout(Stdio::from(out))
        .stderr(Stdio::from(err));
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    let child = cmd.spawn().map_err(|e| format!("Could not start backend: {e}"))?;
    log_line(app, &format!("backend started pid={} port={port}", child.id()));
    *state.child.lock().unwrap() = Some(child);
    *state.port.lock().unwrap() = port;
    Ok(port)
}

/// One background run. The engine sits next to this program (NSIS layout); the data folder comes from the task entry that
/// the engine wrote itself. Holding the engine's stdin open ties its life to ours: if Windows ends this process (time
/// limit, uninstall), the engine ends too. Exit codes: the engine's own, or 2 when it could not be started.
pub fn background_cycle() -> i32 {
    let args: Vec<String> = std::env::args().collect();
    let Some(data) = args.iter().position(|a| a == "--data-dir").and_then(|i| args.get(i + 1)).map(PathBuf::from) else {
        return 2;
    };
    let Some(dir) = std::env::current_exe().ok().and_then(|p| p.parent().map(|d| d.join("backend"))) else {
        return 2;
    };
    let exe = dir.join(if cfg!(windows) { "aba-backend.exe" } else { "aba-backend" });
    if !exe.is_file() || !data.is_dir() {
        return 2;
    }
    let logs = data.join("logs");
    let _ = fs::create_dir_all(&logs);
    let err = File::create(logs.join("background-stderr.log")).map(Stdio::from).unwrap_or_else(|_| Stdio::null());
    let mut cmd = Command::new(&exe);
    cmd.current_dir(&dir)
        .arg("--background-cycle")
        .arg("--data-dir")
        .arg(&data)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(err);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    let Ok(mut child) = cmd.spawn() else { return 2 };
    let stdin = child.stdin.take();
    let mut out = String::new();
    if let Some(mut s) = child.stdout.take() {
        let mut raw = Vec::new();
        let _ = s.read_to_end(&mut raw);
        out = String::from_utf8_lossy(&raw).into_owned();
    }
    let code = child.wait().ok().and_then(|s| s.code()).unwrap_or(2);
    drop(stdin);
    for line in out.lines().filter_map(|l| l.strip_prefix("ABA_TOAST ")).take(5) {
        if let Ok(v) = serde_json::from_str::<serde_json::Value>(line) {
            toast(v["title"].as_str().unwrap_or_default(), v["body"].as_str().unwrap_or_default());
        }
    }
    code
}

/// The same notification the open app shows, without a running Tauri app.
#[cfg(windows)]
fn toast(title: &str, body: &str) {
    let _ = notify_rust::Notification::new()
        .app_id("com.admiralbetanalyst.desktop")
        .summary(&title.chars().take(120).collect::<String>())
        .body(&body.chars().take(400).collect::<String>())
        .show();
}

#[cfg(not(windows))]
fn toast(_title: &str, _body: &str) {}

fn js_string(s: &str) -> String {
    serde_json::to_string(s).unwrap_or_else(|_| "\"\"".into())
}

fn splash(app: &AppHandle, func: &str, msg: &str) {
    let st = app.state::<Splash>();
    match func {
        "showError" => *st.error.lock().unwrap() = Some(msg.to_string()),
        _ => *st.status.lock().unwrap() = Some(msg.to_string()),
    }
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.eval(format!("window.{func} && window.{func}({})", js_string(msg)));
    }
}

/// Start the backend, wait until healthy, then load the UI. Runs on a worker thread.
fn boot(app: AppHandle) {
    *app.state::<Splash>().error.lock().unwrap() = None;
    std::thread::spawn(move || {
        splash(&app, "setStatus", "Starting analysis engine…");
        let port = match start_backend(&app) {
            Ok(p) => p,
            Err(e) => {
                log_line(&app, &format!("start failed: {e}"));
                splash(&app, "showError", &e);
                return;
            }
        };
        let started = Instant::now();
        let mut last_msg = Instant::now();
        loop {
            if health_ok(port) {
                break;
            }
            // early exit of the backend process?
            {
                let state = app.state::<Backend>();
                let mut guard = state.child.lock().unwrap();
                if let Some(child) = guard.as_mut() {
                    if let Ok(Some(status)) = child.try_wait() {
                        let msg = format!(
                            "The analysis engine stopped during start-up ({status}). See logs/backend-stderr.log in {}",
                            data_dir(&app).display()
                        );
                        log_line(&app, &msg);
                        drop(guard);
                        splash(&app, "showError", &msg);
                        return;
                    }
                }
            }
            if started.elapsed() > HEALTH_TIMEOUT {
                let msg = "The analysis engine did not respond in time.".to_string();
                log_line(&app, &msg);
                splash(&app, "showError", &msg);
                return;
            }
            if last_msg.elapsed() > Duration::from_secs(3) {
                splash(
                    &app,
                    "setStatus",
                    &format!("Loading models and database… ({}s)", started.elapsed().as_secs()),
                );
                last_msg = Instant::now();
            }
            std::thread::sleep(Duration::from_millis(300));
        }
        log_line(&app, &format!("backend healthy after {:?}", started.elapsed()));
        if let Some(w) = app.get_webview_window("main") {
            if let Ok(url) = Url::parse(&format!("http://127.0.0.1:{port}/")) {
                let _ = w.navigate(url);
            }
        }
    });
}

#[tauri::command]
fn retry_backend(app: AppHandle) {
    log_line(&app, "retry requested");
    boot(app);
}

#[tauri::command]
fn splash_state(app: AppHandle) -> serde_json::Value {
    let st = app.state::<Splash>();
    let status = st.status.lock().unwrap().clone();
    let error = st.error.lock().unwrap().clone();
    serde_json::json!({ "status": status, "error": error })
}

#[tauri::command]
fn desktop_info(app: AppHandle) -> serde_json::Value {
    let d = data_dir(&app);
    serde_json::json!({
        "version": app.package_info().version.to_string(),
        "data_dir": d.display().to_string(),
        "log_dir": d.join("logs").display().to_string(),
    })
}

#[tauri::command]
fn desktop_notify(app: AppHandle, title: String, body: String) -> Result<(), String> {
    app.notification()
        .builder()
        .title(title.chars().take(120).collect::<String>())
        .body(body.chars().take(400).collect::<String>())
        .show()
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn open_data_dir(app: AppHandle, sub: Option<String>) -> Result<(), String> {
    let mut d = data_dir(&app);
    if let Some(s) = sub {
        // only these known sub-folders; never an arbitrary path from the web view
        if !matches!(s.as_str(), "exports" | "backups" | "logs") {
            return Err("folder not allowed".into());
        }
        d = d.join(s);
        let _ = std::fs::create_dir_all(&d);
    }
    app.opener()
        .open_path(d.display().to_string(), None::<&str>)
        .map_err(|e| e.to_string())
}

fn is_allowed_url(url: &Url) -> bool {
    match url.scheme() {
        "tauri" | "asset" => true,
        "http" | "https" => matches!(url.host_str(), Some("127.0.0.1") | Some("tauri.localhost")),
        _ => false,
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let token = new_token();
    let init_script = format!(
        "Object.defineProperty(window, '__ABA_TOKEN__', {{ value: {}, writable: false, configurable: false }});\
         window.__ABA_DESKTOP__ = true;",
        js_string(&token)
    );

    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            // A second launch focuses the running window instead of starting a second backend on the same DB.
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.unminimize();
                let _ = w.set_focus();
            }
        }))
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .manage(Backend { child: Mutex::new(None), port: Mutex::new(0), token })
        .manage(Splash::default())
        .manage(updates::Updates::default())
        .invoke_handler(tauri::generate_handler![
            retry_backend,
            splash_state,
            desktop_info,
            desktop_notify,
            open_data_dir,
            updates::update_state,
            updates::update_check,
            updates::update_install,
            updates::update_cancel
        ])
        .setup(move |app| {
            let handle = app.handle().clone();
            let nav_handle = app.handle().clone();
            let mut builder = WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()));
            // Installer QA only: WebView2 remote debugging on 127.0.0.1:<port> when the person or script that starts
            // the app sets ABA_WEBVIEW_REMOTE_DEBUGGING_PORT. wry passes its own browser arguments, so WebView2's
            // WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS variable is not applied; this is the same switch, limited to a
            // port number, and logged. Never set by the app or the installer. Windows only.
            if let Some(port) = std::env::var("ABA_WEBVIEW_REMOTE_DEBUGGING_PORT")
                .ok()
                .and_then(|p| p.trim().parse::<u16>().ok())
                .filter(|p| *p >= 1024)
            {
                if cfg!(windows) {
                    builder = builder.additional_browser_args(&format!(
                        "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection \
                         --autoplay-policy=no-user-gesture-required --remote-debugging-port={port}"
                    ));
                    log_line(&handle, &format!("WebView2 remote debugging enabled on 127.0.0.1:{port} (QA switch)"));
                }
            }
            builder
                .title("AdmiralBet Analyst")
                .inner_size(1440.0, 900.0)
                .min_inner_size(1100.0, 700.0)
                .center()
                .initialization_script(&init_script)
                .on_navigation(move |url| {
                    if is_allowed_url(url) {
                        return true;
                    }
                    // External links (documentation, provider sites) open in the system browser.
                    if matches!(url.scheme(), "http" | "https") {
                        let _ = nav_handle.opener().open_url(url.as_str(), None::<&str>);
                    }
                    false
                })
                .build()?;
            log_line(&handle, "desktop shell started");
            updates::remove_old_downloads(&handle);
            boot(handle);
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building the application")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                stop_backend(app);
            }
        });
}
