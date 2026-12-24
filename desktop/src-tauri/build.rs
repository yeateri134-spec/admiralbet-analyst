fn main() {
    // App commands are listed in an app manifest so the ACL can grant them per origin (capabilities/):
    // remote content (the dashboard on 127.0.0.1) may call an app command only when a capability allows it.
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(
        tauri_build::AppManifest::new().commands(&[
            "retry_backend",
            "splash_state",
            "desktop_info",
            "desktop_notify",
            "open_data_dir",
            "update_state",
            "update_check",
            "update_install",
            "update_cancel",
        ]),
    ))
    .expect("failed to run tauri-build");
}
