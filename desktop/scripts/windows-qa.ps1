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
  For the WebView2 smoke test it sets, only while that test runs, the per-app policy value
  HKCU\Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments (remote debugging on port 9222),
  which may need an elevated PowerShell; it is removed again at the end.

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

function Record([string]$Check, [string]$Status, [string]$Detail = "") {
  $Results.Add([pscustomobject]@{ check = $Check; status = $Status; detail = $Detail })
  Write-Host ("[{0}] {1} {2}" -f $Status, $Check, $Detail)
}
function Assert([string]$Check, [bool]$Ok, [string]$Detail = "") {
  if ($Ok) { Record $Check "PASS" $Detail } else { Record $Check "FAIL" $Detail }
}

function Get-UninstallEntry {
  Get-ChildItem "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall" -ErrorAction SilentlyContinue |
    Get-ItemProperty | Where-Object { $_.DisplayName -like "AdmiralBet Analyst*" } | Select-Object -First 1
}
function Get-InstallDir {
  $e = Get-UninstallEntry
  if (-not $e) { return $null }
  $u = ($e.UninstallString -replace '"', '')
  return (Split-Path $u -Parent)
}
function Get-AppExe {
  $dir = Get-InstallDir
  if (-not $dir -or -not (Test-Path $dir)) { return $null }
  Get-ChildItem $dir -Filter "*.exe" | Where-Object { $_.Name -notlike "uninstall*" } | Select-Object -First 1
}
function Wait-NoBackend([int]$Seconds) {
  for ($i = 0; $i -lt $Seconds; $i++) {
    if (-not (Get-Process -Name "aba-backend" -ErrorAction SilentlyContinue)) { return $true }
    Start-Sleep -Seconds 1
  }
  return $false
}
$CdpKey = "HKCU:\Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments"
function Enable-Cdp {
  # Remote debugging for the test only. The shell (wry) passes its own AdditionalBrowserArguments, and with it
  # the WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS variable is not applied (seen in CI: the browser process had no
  # --remote-debugging-port), so the documented per-app policy value is used and removed again by Disable-Cdp.
  try {
    New-Item -Path $CdpKey -Force | Out-Null
    New-ItemProperty -Path $CdpKey -Name (Get-AppExe).Name -Value "--remote-debugging-port=9222" -PropertyType String -Force | Out-Null
    return $true
  } catch { Write-Host "could not enable WebView2 remote debugging: $($_.Exception.Message)"; return $false }
}
function Disable-Cdp {
  $exe = Get-AppExe
  $name = if ($exe) { $exe.Name } else { "admiralbet-analyst.exe" }
  Remove-ItemProperty -Path $CdpKey -Name $name -ErrorAction SilentlyContinue
  if ((Test-Path $CdpKey) -and -not (Get-Item $CdpKey).Property) { Remove-Item $CdpKey -ErrorAction SilentlyContinue }
}
function Get-AppWebViews {
  # WebView2 processes of THIS app only (its user data folder is under %LOCALAPPDATA%\<app id>)
  @(Get-CimInstance Win32_Process -Filter "Name='msedgewebview2.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*$AppId*" })
}
function Wait-NoWebView([int]$Seconds) {
  # a WebView2 browser process left from an earlier start would be reused, and it ignores new browser arguments
  for ($i = 0; $i -lt $Seconds; $i++) {
    if ((Get-AppWebViews).Count -eq 0) { return 0 }
    Start-Sleep -Seconds 1
  }
  $left = Get-AppWebViews
  $left | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  return $left.Count
}
function Show-Diagnostics([string]$Title, [int]$LogFrom) {
  Write-Host "----- diagnostics: $Title"
  Write-Host "desktop.log (this start):"
  Log-Lines $LogFrom | Select-Object -Last 25 | ForEach-Object { Write-Host "  $_" }
  $stderr = Join-Path $DataDir "logs\backend-stderr.log"
  if (Test-Path $stderr) {
    Write-Host "backend-stderr.log (last 15 lines):"
    Get-Content $stderr -Tail 15 | ForEach-Object { Write-Host "  $_" }
  }
}
function Show-CdpDiagnostics {
  Write-Host "----- diagnostics: WebView2 remote debugging"
  $listen = @(Get-NetTCPConnection -State Listen -LocalPort 9222 -ErrorAction SilentlyContinue)
  Write-Host "  port 9222 listening: $($listen.Count -gt 0) $(($listen | ForEach-Object { 'pid ' + $_.OwningProcess }) -join ', ')"
  try { Write-Host "  /json/version: $((Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 http://127.0.0.1:9222/json/version).Content)" }
  catch { Write-Host "  /json/version: $($_.Exception.Message)" }
  Get-AppWebViews | Where-Object { $_.CommandLine -notlike "*--type=*" } | ForEach-Object {
    $cl = $_.CommandLine
    $flags = ([regex]::Matches($cl, "--[a-z0-9-]+(=[^ ""]*)?") | ForEach-Object { $_.Value } |
      Where-Object { $_ -notlike "--user-data-dir*" }) -join " "
    Write-Host "  browser process $($_.ProcessId) parent $($_.ParentProcessId): $flags"
  }
  Write-Host "  WEBVIEW2 environment variables of this script: $((Get-ChildItem env: | Where-Object Name -like 'WEBVIEW2*' | ForEach-Object { $_.Name }) -join ', ')"
}
function Wait-Uninstalled([string]$Dir, [int]$Seconds) {
  # the NSIS uninstaller copies itself to %TEMP% and keeps deleting files after the first process has returned
  for ($i = 0; $i -lt $Seconds; $i++) {
    $running = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Name -like "Un_*" -or $_.Name -like "Au_*" })
    $files = if (Test-Path $Dir) { @(Get-ChildItem $Dir -Recurse -File -ErrorAction SilentlyContinue) } else { @() }
    if ((-not (Get-UninstallEntry)) -and $running.Count -eq 0 -and $files.Count -eq 0) { return $true }
    Start-Sleep -Seconds 1
  }
  Write-Host "uninstall still not finished after $Seconds s: uninstaller processes $($running.Count), files left $($files.Count)"
  $files | Select-Object -First 10 | ForEach-Object { Write-Host "  $($_.FullName)" }
  return $false
}
function Log-Lines([int]$From) {
  if (-not (Test-Path $LogFile)) { return @() }
  return @(Get-Content $LogFile | Select-Object -Skip $From)
}
function Log-Count { if (Test-Path $LogFile) { return @(Get-Content $LogFile).Count } else { return 0 } }

function Install([string]$Path) {
  $p = Start-Process -FilePath $Path -ArgumentList "/S" -PassThru -Wait
  Start-Sleep -Seconds 3
  return $p.ExitCode
}

function Start-App([switch]$Cdp, [hashtable]$ExtraEnv = @{}, [int]$TimeoutS = 180, [switch]$ExpectFailure) {
  $exe = Get-AppExe
  if (-not $exe) { throw "installed app executable not found" }
  if ($Cdp) {
    $killed = Wait-NoWebView 30
    if ($killed -gt 0) { Write-Host "stopped $killed WebView2 process(es) left from an earlier start" }
    [void](Enable-Cdp)
  }
  $from = Log-Count
  $saved = @{}
  $envs = @{} + $ExtraEnv
  if ($Cdp) { $envs["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = "--remote-debugging-port=9222" }
  foreach ($k in $envs.Keys) { $saved[$k] = [Environment]::GetEnvironmentVariable($k); Set-Item "env:$k" $envs[$k] }
  try { $proc = Start-Process -FilePath $exe.FullName -PassThru }
  finally {
    foreach ($k in $saved.Keys) {
      if ($null -eq $saved[$k]) { Remove-Item "env:$k" -ErrorAction SilentlyContinue } else { Set-Item "env:$k" $saved[$k] }
    }
  }
  $port = $null; $healthy = $false; $failed = $false
  for ($i = 0; $i -lt $TimeoutS -and -not ($healthy -or $failed); $i++) {
    Start-Sleep -Seconds 1
    $new = Log-Lines $from
    if ($new | Select-String -Pattern "backend healthy" -Quiet) { $healthy = $true }
    if ($new | Select-String -Pattern "start failed|stopped during start-up" -Quiet) { $failed = $true }
  }
  $m = (Log-Lines $from | Select-String -Pattern "port=(\d+)" | Select-Object -Last 1)
  if ($m) { $port = [int]$m.Matches[0].Groups[1].Value }
  if (-not $healthy -and -not $ExpectFailure) { Show-Diagnostics "start did not become healthy" $from }
  if ($Cdp) { Start-Sleep -Seconds 3; Show-CdpDiagnostics }
  return [pscustomobject]@{ Proc = $proc; Port = $port; Healthy = $healthy; Failed = $failed; LogFrom = $from }
}

function Close-App($app) {
  $from = Log-Count
  $p = $app.Proc
  $p.Refresh()
  $how = "CloseMainWindow"
  $sent = $false
  if ($p.MainWindowHandle -ne [IntPtr]::Zero) { $sent = $p.CloseMainWindow() }
  if (-not $sent) { $how = "taskkill (WM_CLOSE, no /F)"; & taskkill.exe /PID $p.Id | Out-Null }
  $exited = $p.WaitForExit(30000)
  if (-not $exited) { Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue }
  $lines = Log-Lines $from
  return [pscustomobject]@{
    How = $how; Exited = $exited
    StoppedCleanly = [bool]($lines | Select-String -Pattern "backend stopped" -Quiet)
    Killed = [bool]($lines | Select-String -Pattern "backend killed after timeout" -Quiet)
  }
}

function Db-Query([string]$Sql) {
  # read-only query through Python's sqlite3 (available on the CI runner; on a PC, install Python or skip)
  $py = Get-Command python -ErrorAction SilentlyContinue
  if (-not $py) { return $null }
  $code = "import sqlite3,sys,pathlib; c=sqlite3.connect(pathlib.Path(sys.argv[1]).resolve().as_uri()+'?mode=ro', uri=True); r=c.execute(sys.argv[2]).fetchone(); print(r[0] if r else '')"
  return (& $py.Source -c $code $DbFile $Sql).Trim()
}
function Db-Exec([string]$Sql) {
  $py = Get-Command python -ErrorAction SilentlyContinue
  if (-not $py) { return $false }
  $code = "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute(sys.argv[2]); c.commit(); c.close()"
  & $py.Source -c $code $DbFile $Sql
  return $LASTEXITCODE -eq 0
}

function Run-Smoke([string]$Mode) {
  if (-not $SmokeScript -or -not (Test-Path $SmokeScript)) { Disable-Cdp; Record "WebView2 smoke ($Mode)" "NOT RUN" "smoke script not provided"; return }
  if (-not (Get-Command node -ErrorAction SilentlyContinue)) { Disable-Cdp; Record "WebView2 smoke ($Mode)" "NOT RUN" "Node.js not installed"; return }
  $env:NODE_PATH = $NodeModules
  & node $SmokeScript $Mode $OutDir $ExpectedVersion
  Assert "WebView2 smoke test ($Mode) - details in webview-$Mode.json" ($LASTEXITCODE -eq 0)
  Disable-Cdp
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
  Disable-Cdp
  Get-Process -Name "aba-backend" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
  if (Test-Path (Join-Path $DataDir "logs")) { Copy-Item -Recurse -Force (Join-Path $DataDir "logs") (Join-Path $OutDir "app-logs") }
  $Results | ConvertTo-Json -Depth 4 | Set-Content (Join-Path $OutDir "windows-qa.json") -Encoding utf8
  $Results | Format-Table -AutoSize | Out-String -Width 220 | Write-Host
}
$failed = @($Results | Where-Object { $_.status -eq "FAIL" })
if ($failed.Count -gt 0) { Write-Host "$($failed.Count) check(s) FAILED"; exit 1 }
Write-Host "all executed checks passed ($(@($Results | Where-Object { $_.status -eq 'NOT RUN' }).Count) not run)"
exit 0
