//! Updates of the installed app.
//!
//! * The newest version is described by `latest.json` of this project's public GitHub release (fixed address in
//!   tauri.conf.json, HTTPS). Checking downloads that file only; nothing about the user is sent.
//! * Nothing is installed without a click. The installer is accepted only with a signature of the project's key, and the
//!   signature must name the announced version (`requireSignedVersion`), so an older signed release cannot be offered as new.
//! * Before the installer starts, the backend confirms that no job is running and stores a verified backup of the database.
//! * The installer replaces the program files, keeps the data folder and starts the app again.

use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::sync::Mutex;
use std::time::Duration;

use serde::Serialize;
use tauri::{async_runtime::JoinHandle, AppHandle, Manager};
use tauri_plugin_updater::{Error, Update, UpdaterExt};

use crate::{boot, log_line, stop_backend, Backend};

/// What the dashboard shows. `phase`: idle, checking, current, available, downloading, waiting (a job is running),
/// installing, failed (an update could not be installed), unreachable (the check itself failed).
#[derive(Clone, Default, Serialize)]
pub struct Status {
    phase: String,
    current: String,
    latest: Option<String>,
    notes: Option<String>,
    received: u64,
    total: Option<u64>,
    message: Option<String>,
    /// false where the app cannot install by itself (not Windows)
    can_install: bool,
}

#[derive(Default)]
pub struct Updates {
    status: Mutex<Status>,
    found: Mutex<Option<Update>>,
    task: Mutex<Option<JoinHandle<()>>>,
}

fn busy(phase: &str) -> bool {
    matches!(phase, "checking" | "downloading" | "waiting" | "installing")
}

fn status(app: &AppHandle) -> Status {
    let mut s = app.state::<Updates>().status.lock().unwrap().clone();
    if s.phase.is_empty() {
        s.phase = "idle".into();
    }
    s.current = app.package_info().version.to_string();
    s.can_install = cfg!(windows);
    s
}

fn change(app: &AppHandle, f: impl FnOnce(&mut Status)) {
    f(&mut app.state::<Updates>().status.lock().unwrap());
}

/// Sets the phase if no check or installation is active. One lock for the question and the change: two clicks at the
/// same moment start one download.
fn begin(app: &AppHandle, phase: &str) -> bool {
    let st = app.state::<Updates>();
    let mut s = st.status.lock().unwrap();
    if busy(&s.phase) {
        return false;
    }
    s.phase = phase.into();
    s.message = None;
    true
}

fn fail(app: &AppHandle, phase: &str, message: String) {
    log_line(app, &format!("update: {phase}: {message}"));
    change(app, |s| {
        s.phase = phase.into();
        s.message = Some(message);
    });
}

fn explain(e: &Error) -> String {
    match e {
        Error::Minisign(_) | Error::Base64(_) | Error::SignatureUtf8(_) | Error::SignedVersionMismatch { .. } | Error::MissingSignedVersion => {
            format!("The downloaded file is not signed as this project's release, so it was refused. Nothing was changed. ({e})")
        }
        Error::ReleaseNotFound => "No published version was found.".into(),
        Error::Reqwest(_) | Error::Network(_) => format!("The download server could not be reached. ({e})"),
        _ => e.to_string(),
    }
}

/// POST to our own backend, with the per-launch token. Returns the HTTP status and the body.
fn post_backend(app: &AppHandle, path: &str) -> Result<(u16, String), String> {
    let st = app.state::<Backend>();
    let port = *st.port.lock().unwrap();
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let mut s = TcpStream::connect_timeout(&addr, Duration::from_secs(3)).map_err(|e| e.to_string())?;
    let _ = s.set_read_timeout(Some(Duration::from_secs(300)));      // the backup of a large database
    let req = format!(
        "POST {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-ABA-Token: {}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n",
        st.token
    );
    s.write_all(req.as_bytes()).map_err(|e| e.to_string())?;
    let mut raw = Vec::new();
    s.read_to_end(&mut raw).map_err(|e| e.to_string())?;
    let text = String::from_utf8_lossy(&raw);
    let code = text.split(' ').nth(1).and_then(|c| c.parse().ok()).ok_or("no answer from the analysis engine")?;
    Ok((code, text.split_once("\r\n\r\n").map(|(_, b)| b.to_string()).unwrap_or_default()))
}

fn detail(body: &str) -> String {
    serde_json::from_str::<serde_json::Value>(body)
        .ok()
        .and_then(|v| v["detail"].as_str().map(str::to_string))
        .unwrap_or_else(|| body.chars().take(200).collect())
}

#[tauri::command]
pub fn update_state(app: AppHandle) -> Status {
    status(&app)
}

#[tauri::command]
pub async fn update_check(app: AppHandle) -> Status {
    if !begin(&app, "checking") {
        return status(&app);
    }
    let on_exit = app.clone();
    let updater = app
        .updater_builder()
        .timeout(Duration::from_secs(20))
        .configure_client(|c| c.connect_timeout(Duration::from_secs(15)).read_timeout(Duration::from_secs(60)))
        .on_before_exit(move || {
            // the installer replaces the backend's files: it must have ended before the installer starts
            stop_backend(&on_exit);
            on_exit.cleanup_before_exit();
        })
        .build();
    let result = match updater {
        Ok(u) => u.check().await,
        Err(e) => Err(e),
    };
    match result {
        Ok(Some(mut u)) => {
            u.timeout = None;       // the limit above is for the check; the download is limited by a stalled connection only
            log_line(&app, &format!("update: version {} is available", u.version));
            change(&app, |s| {
                s.phase = "available".into();
                s.latest = Some(u.version.clone());
                s.notes = u.body.clone();
            });
            *app.state::<Updates>().found.lock().unwrap() = Some(u);
        }
        Ok(None) => change(&app, |s| {
            s.phase = "current".into();
            s.latest = None;
        }),
        Err(e) => fail(&app, "unreachable", explain(&e)),
    }
    status(&app)
}

#[tauri::command]
pub fn update_install(app: AppHandle) -> Result<Status, String> {
    if !cfg!(windows) {
        return Err("On this system the new version is installed from the release page.".into());
    }
    let found = app.state::<Updates>().found.lock().unwrap().clone();
    let Some(update) = found else { return Err("Check for updates first.".into()) };
    if begin(&app, "downloading") {
        change(&app, |s| {
            s.received = 0;
            s.total = None;
        });
        let task = tauri::async_runtime::spawn(install(app.clone(), update));
        *app.state::<Updates>().task.lock().unwrap() = Some(task);
    }
    Ok(status(&app))
}

/// Stops the download or the wait for a running job. Once the installer is being started it is too late.
#[tauri::command]
pub fn update_cancel(app: AppHandle) -> Status {
    {
        let st = app.state::<Updates>();
        let mut s = st.status.lock().unwrap();
        if matches!(s.phase.as_str(), "downloading" | "waiting") {
            if let Some(t) = st.task.lock().unwrap().take() {
                t.abort();
            }
            s.phase = "available".into();
            s.message = None;
        }
    }
    status(&app)
}

/// The updater leaves the installer it started in the temporary folder. Called at every start, before an update can begin.
pub fn remove_old_downloads(app: &AppHandle) {
    let start = format!("{}-", app.package_info().name);
    let Ok(entries) = std::fs::read_dir(std::env::temp_dir()) else { return };
    for e in entries.flatten() {
        let name = e.file_name().to_string_lossy().to_string();
        if name.starts_with(&start) && name.contains("-updater-") && e.path().is_dir() && std::fs::remove_dir_all(e.path()).is_ok() {
            log_line(app, &format!("update: removed the used installer {name}"));
        }
    }
}

async fn install(app: AppHandle, update: Update) {
    log_line(&app, &format!("update: downloading version {}", update.version));
    let progress = app.clone();
    let bytes = match update
        .download(
            move |n, total| {
                change(&progress, |s| {
                    s.received += n as u64;
                    s.total = total;
                })
            },
            || {},
        )
        .await
    {
        Ok(b) => b,                 // the signature was checked by download()
        Err(e) => return fail(&app, "failed", explain(&e)),
    };
    log_line(&app, "update: signature is valid");
    loop {
        let a = app.clone();
        let answer = tauri::async_runtime::spawn_blocking(move || post_backend(&a, "/api/system/update/prepare")).await;
        match answer.map_err(|e| e.to_string()).and_then(|r| r) {
            Ok((200, _)) => break,
            Ok((409, body)) => change(&app, |s| {
                s.phase = "waiting".into();
                s.message = Some(detail(&body));
            }),
            Ok((_, body)) => return fail(&app, "failed", format!("No backup could be made, so nothing was installed. {}", detail(&body))),
            Err(e) => return fail(&app, "failed", format!("No backup could be made, so nothing was installed. ({e})")),
        }
        let _ = tauri::async_runtime::spawn_blocking(|| std::thread::sleep(Duration::from_secs(5))).await;
    }
    {
        // the same lock as update_cancel: after this change a cancel does nothing
        let st = app.state::<Updates>();
        let mut s = st.status.lock().unwrap();
        if !busy(&s.phase) {
            return;
        }
        s.phase = "installing".into();
        s.message = None;
    }
    log_line(&app, "update: backup stored, starting the installer");
    // on Windows this ends the program; a return means that the installer did not start
    if let Err(e) = update.install(&bytes) {
        fail(&app, "failed", format!("The installer could not be started; the old version stays. ({e})"));
        if app.state::<Backend>().child.lock().unwrap().is_none() {
            boot(app.clone());
        }
    }
}
