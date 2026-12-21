; NSIS hooks of the AdmiralBet Analyst installer (bundle > windows > nsis > installerHooks in tauri.conf.json).
;
; The analysis engine is a PyInstaller folder (backend\aba-backend.exe + backend\_internal\...). Installing a new
; version over an old one only overwrites files with the same name, so files of the old version that the new one
; no longer has (an older library version, a removed module) would stay next to the new ones, and the uninstaller,
; which removes only its own files, would leave them behind. Found by the Windows installer QA (upgrade 0.2.0 ->
; 0.3.0 left apscheduler-3.11.3.dist-info beside 3.11.4).
;
; Only a folder that holds our backend executable is removed. User data (database, backups, logs) lives in
; %APPDATA%\com.admiralbetanalyst.desktop and is never touched here.

!macro NSIS_HOOK_PREINSTALL
  IfFileExists "$INSTDIR\backend\aba-backend.exe" 0 +2
    RMDir /r "$INSTDIR\backend"
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  IfFileExists "$INSTDIR\backend\aba-backend.exe" 0 +2
    RMDir /r "$INSTDIR\backend"
!macroend
