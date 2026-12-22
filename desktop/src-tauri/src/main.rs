// Prevents an extra console window on Windows in release builds.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    // Started by Windows Task Scheduler while the app is closed: no window, no second instance check.
    if std::env::args().any(|a| a == "--background-cycle") {
        std::process::exit(admiralbet_analyst_lib::background_cycle());
    }
    admiralbet_analyst_lib::run()
}
