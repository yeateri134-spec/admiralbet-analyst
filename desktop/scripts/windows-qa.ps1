<#
.SYNOPSIS
  Installer and desktop QA for AdmiralBet Analyst on Windows (CI runner or a physical PC).

.DESCRIPTION
  Runs the installed app for real and records every check as PASS / FAIL / NOT RUN (with the reason):
    1. upgrade path: install the PREVIOUS installer (if given), run it, write a marker row (settings table), close it;
    2. install the NEW installer over it (or clean), check version, registry entry, start-up, health,
       per-launch token, schema version, that the marker survived (database persistence);
    3. WebView2 smoke test over CDP (pages, CSP, token, Tauri bridge) - needs Node + playwright-core;
    4. graceful close: backend stopped by the shell, no orphan process;
    5. hard kill of the app: the backend notices (stdin pipe closed) and exits by itself, no orphan;
    6. loading screen under the CSP when the backend cannot start (error + Retry shown);
    7. uninstall: program files and registry entry removed, user data kept, no process left;
    8. reinstall after uninstall: the kept database is picked up again.
  Evidence (JSON summary, desktop/backend logs, screenshots) goes to -OutDir.

  WARNING on a physical PC: this installs and uninstalls the app and writes a QA marker row into the app's
  database under %APPDATA%\com.admiralbetanalyst.desktop. Back up that folder first, or run it on a test account.
  For the WebView2 smoke test the app is started with ABA_WEBVIEW_REMOTE_DEBUGGING_PORT=9222 (remote debugging
  on 127.0.0.1 for that start only).

.EXAMPLE
  pwsh -File windows-qa.ps1 -Installer ".\AdmiralBet Analyst_0.3.0_x64-setup.exe" -ExpectedVersion 0.3.0
#>
param(
  [Parameter(Mandatory = $true)] [string]$Installer,
  [Parameter(Mandatory = $true)] [string]$ExpectedVersion,
  [string]$PreviousInstaller = "",
  [string]$OutDir = "qa-evidence",
  [string]$SmokeScript = "",
  [string]$NodeModules = ""
)
$ErrorActionPreference = "Stop"
$AppId = "com.admiralbetanalyst.desktop"
$DataDir = Join-Path $env:APPDATA $AppId
$LogFile = Join-Path $DataDir "logs\desktop.log"
$DbFile = Join-Path $DataDir "analyst.sqlite3"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$OutDir = (Resolve-Path $OutDir).Path
$Results = [System.Collections.Generic.List[object]]::new()

. (Join-Path $PSScriptRoot "windows-qa-lib.ps1")

function Run-Smoke([string]$Mode) {
  if (-not $SmokeScript -or -not (Test-Path $SmokeScript)) { Record "WebView2 smoke ($Mode)" "NOT RUN" "smoke script not provided"; return }
  if (-not (Get-Command node -ErrorAction SilentlyContinue)) { Record "WebView2 smoke ($Mode)" "NOT RUN" "Node.js not installed"; return }
  $env:NODE_PATH = $NodeModules
  & node $SmokeScript $Mode $OutDir $ExpectedVersion
  Assert "WebView2 smoke test ($Mode) - details in webview-$Mode.json" ($LASTEXITCODE -eq 0)
}

try {
  # ------------------------------------------------------------------ 1. previous version (upgrade path)
  $upgradeTested = $false
  if ($PreviousInstaller -and (Test-Path $PreviousInstaller)) {
    $rc = Install $PreviousInstaller
    $prevVer = (Get-UninstallEntry).DisplayVersion
    Assert "previous version installed" ($rc -eq 0 -and $prevVer) "version $prevVer"
    $a = Start-App
    Assert "previous version starts and its backend is healthy" $a.Healthy "port $($a.Port)"
    $c = Close-App $a
    Assert "previous version closes" $c.Exited $c.How
    $prevSchema = Db-Query "SELECT MAX(version) FROM schema_version"
    # a settings row exists in every schema version (0.2.0 is v4, before audit_log); unknown keys are ignored by the app
    $marked = Db-Exec "INSERT OR REPLACE INTO settings(key, value_json) VALUES ('qa.upgrade-marker', '1')"
    Assert "marker row written into the previous version's database" $marked "schema v$prevSchema"
    $upgradeTested = $marked
  } else {
    Record "upgrade from the previous version" "NOT RUN" "no previous installer available (artifact expired or not given); the new build is installed clean"
  }

  # ------------------------------------------------------------------ 2. new version
  $rc = Install $Installer
  $entry = Get-UninstallEntry
  $exe = Get-AppExe
  Assert "new version installed (exit code $rc)" ($rc -eq 0 -and $exe) ($exe.FullName)
  Assert "registry entry shows the new version" ($entry.DisplayVersion -eq $ExpectedVersion) "DisplayVersion $($entry.DisplayVersion)"
  $backendExe = Get-ChildItem (Split-Path $exe.FullName) -Recurse -Filter "aba-backend.exe" | Select-Object -First 1
  Assert "bundled backend present" ([bool]$backendExe)
  if ($backendExe) {
    # an upgrade must not leave the previous version's Python packages next to the new ones
    $dists = Get-ChildItem (Join-Path $backendExe.DirectoryName "_internal") -Directory -Filter "*.dist-info" -ErrorAction SilentlyContinue
    $dupes = @($dists | Group-Object { ($_.Name -replace '-[^-]+\.dist-info$', '').ToLower().Replace('_', '-') } |
      Where-Object Count -gt 1 | ForEach-Object { ($_.Group.Name) -join " + " })
    Assert "no stale package of the previous version in the backend folder" ($dupes.Count -eq 0) ($dupes -join "; ")
  }
  $a = Start-App -Cdp
  Assert "app starts and the backend becomes healthy" $a.Healthy "port $($a.Port)"
  if (-not $a.Healthy) { throw "app did not become healthy" }
  $h = Invoke-RestMethod "http://127.0.0.1:$($a.Port)/api/health"
  Assert "health endpoint" ($h.ok -eq $true) "version $($h.version)"
  $tokenRefused = $false
  try { Invoke-RestMethod "http://127.0.0.1:$($a.Port)/api/overview" | Out-Null } catch { $tokenRefused = ($_.Exception.Response.StatusCode.value__ -eq 403) }
  Assert "API refuses calls without the per-launch token" $tokenRefused
  $schema = Db-Query "SELECT MAX(version) FROM schema_version"
  Assert "database migrated to the current schema" ([int]$schema -ge 10) "schema v$schema"
  if ($upgradeTested) {
    $n = Db-Query "SELECT COUNT(*) FROM settings WHERE key='qa.upgrade-marker'"
    Assert "upgrade kept the existing database (marker row present)" ($n -eq "1") "markers: $n"
  }
  $bk = Db-Query "SELECT COUNT(*) FROM sqlite_master WHERE name='jobs'"
  Assert "Phase 5 tables present after upgrade" ($bk -eq "1")
  Run-Smoke "app"

  # ------------------------------------------------------------------ 3. graceful close
  $c = Close-App $a
  Assert "app exits on window close" $c.Exited $c.How
  Assert "shell stopped the backend cleanly (no kill needed)" ($c.StoppedCleanly -and -not $c.Killed)
  Assert "no backend process left after close" (Wait-NoBackend 15)

  # ------------------------------------------------------------------ 4. hard kill of the shell
  $a = Start-App
  Assert "second start healthy" $a.Healthy "port $($a.Port)"
  Stop-Process -Id $a.Proc.Id -Force
  Assert "backend exits by itself after the app was killed (no orphan)" (Wait-NoBackend 20)

  # ------------------------------------------------------------------ 5. loading screen when the backend cannot start
  $a = Start-App -Cdp -ExtraEnv @{ "ABA_DEV_BACKEND" = "C:\aba-qa-no-such-backend"; "ABA_PYTHON" = "C:\aba-qa-no-such-python.exe" } -TimeoutS 60 -ExpectFailure
  Assert "start-up failure is reported (not a hang)" $a.Failed
  Run-Smoke "splash"
  Stop-Process -Id $a.Proc.Id -Force -ErrorAction SilentlyContinue
  Assert "no backend process after the failed start" (Wait-NoBackend 10)

  # ------------------------------------------------------------------ 6. uninstall
  $dir = Get-InstallDir
  $un = (Get-UninstallEntry).UninstallString -replace '"', ''
  Start-Process -FilePath $un -ArgumentList "/S" -Wait
  $gone = Wait-Uninstalled $dir 120
  Assert "uninstall removes the program and its registry entry (uninstaller finished)" $gone $dir
  Assert "uninstall keeps the user's data (database)" (Test-Path $DbFile) $DbFile
  Assert "no app or backend process after uninstall" ((Wait-NoBackend 5) -and -not (Get-Process | Where-Object { $_.Path -like "$dir*" }))

  # ------------------------------------------------------------------ 7. reinstall picks the data up again
  $rc = Install $Installer
  $a = Start-App
  Assert "reinstall starts healthy" $a.Healthy
  if ($upgradeTested) {
    $n = Db-Query "SELECT COUNT(*) FROM settings WHERE key='qa.upgrade-marker'"
    Assert "reinstall uses the kept database" ($n -eq "1") "markers: $n"
  }
  $c = Close-App $a
  Assert "final close clean" ($c.Exited -and (Wait-NoBackend 15)) $c.How
}
catch {
  Record "QA script" "FAIL" $_.Exception.Message
}
finally {
  Get-Process -Name "aba-backend" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
  if (Test-Path (Join-Path $DataDir "logs")) { Copy-Item -Recurse -Force (Join-Path $DataDir "logs") (Join-Path $OutDir "app-logs") }
  $Results | ConvertTo-Json -Depth 4 | Set-Content (Join-Path $OutDir "windows-qa.json") -Encoding utf8
  $Results | Format-Table -AutoSize | Out-String -Width 220 | Write-Host
}
$failed = @($Results | Where-Object { $_.status -eq "FAIL" })
if ($failed.Count -gt 0) { Write-Host "$($failed.Count) check(s) FAILED"; exit 1 }
Write-Host "all executed checks passed ($(@($Results | Where-Object { $_.status -eq 'NOT RUN' }).Count) not run)"
exit 0
