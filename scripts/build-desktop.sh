#!/usr/bin/env bash
# Builds the desktop app on Linux (.deb) or macOS. Windows: use scripts/build-desktop.ps1 or the CI workflow.
# Requires: Python 3.11+, Node 20+, Rust (rustup), and on Linux the Tauri system packages
# (libwebkit2gtk-4.1-dev libsoup-3.0-dev libjavascriptcoregtk-4.1-dev librsvg2-dev).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT/backend"
python3 -m pip install -r requirements.txt pyinstaller
python3 -m pytest -q
cd "$ROOT/frontend" && npm ci && npm run build
cd "$ROOT/backend" && pyinstaller aba-backend.spec --noconfirm
RES="$ROOT/desktop/src-tauri/resources/backend"
find "$RES" -mindepth 1 ! -name .gitkeep -exec rm -rf {} + 2>/dev/null || true
cp -r "$ROOT/backend/dist/aba-backend/." "$RES/"
cd "$ROOT/desktop" && npm ci
if [[ "$(uname)" == "Darwin" ]]; then npx tauri build --bundles app; else npx tauri build --bundles deb; fi
echo "Bundles: $ROOT/desktop/src-tauri/target/release/bundle/"
