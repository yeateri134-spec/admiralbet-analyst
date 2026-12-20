# Builds the Windows installer locally. Requires Python 3.11+, Node 20+, Rust (rustup, MSVC toolchain)
# and the "Desktop development with C++" build tools. Output: desktop\src-tauri\target\release\bundle\nsis\*.exe
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location "$Root\backend"
python -m pip install -r requirements.txt pyinstaller
python -m pytest -q
Set-Location "$Root\frontend"; npm ci; npm run build
Set-Location "$Root\backend"; pyinstaller aba-backend.spec --noconfirm
$Res = "$Root\desktop\src-tauri\resources\backend"
Get-ChildItem $Res -Exclude .gitkeep | Remove-Item -Recurse -Force
Copy-Item -Recurse -Force "$Root\backend\dist\aba-backend\*" $Res
Set-Location "$Root\desktop"; npm ci; npx tauri build --bundles nsis
Write-Host "Installer: $Root\desktop\src-tauri\target\release\bundle\nsis\"
