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

; Background runs (Windows Task Scheduler, only if the user turned them on in the app): a run in progress is ended first,
; because it holds files of the backend folder open. The entry itself is removed by a real uninstall only; after an
; upgrade the app compares it with its setting at the next start. One entry per Windows user, see core/windows_task.py.

!macro ABA_END_BACKGROUND
  Push $0
  Push $1
  ReadEnvStr $1 USERNAME
  nsExec::Exec '"$SYSDIR\schtasks.exe" /End /TN "AdmiralBet Analyst Background ($1)"'
  Pop $0
  ${If} $0 == 0
    Sleep 4000
  ${EndIf}
  Pop $1
  Pop $0
!macroend

!macro NSIS_HOOK_PREINSTALL
  !insertmacro ABA_END_BACKGROUND
  IfFileExists "$INSTDIR\backend\aba-backend.exe" 0 +2
    RMDir /r "$INSTDIR\backend"
!macroend

!macro NSIS_HOOK_PREUNINSTALL
  !insertmacro ABA_END_BACKGROUND
  ${If} $UpdateMode <> 1
    Push $0
    Push $1
    ReadEnvStr $1 USERNAME
    nsExec::Exec '"$SYSDIR\schtasks.exe" /Delete /F /TN "AdmiralBet Analyst Background ($1)"'
    Pop $0
    Pop $1
    Pop $0
  ${EndIf}
  IfFileExists "$INSTDIR\backend\aba-backend.exe" 0 +2
    RMDir /r "$INSTDIR\backend"
!macroend
