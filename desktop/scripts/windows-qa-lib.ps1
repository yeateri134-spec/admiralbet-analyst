# Shared helpers of the Windows installer QA (windows-qa.ps1) and the user walk-through (windows-user-test.ps1).
# Dot-sourced: the caller defines $AppId, $DataDir, $LogFile, $DbFile and $Results first.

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
function Get-AppProcess {
  $exe = Get-AppExe
  if ($exe) { Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $exe.FullName } }
}
function Wait-NoBackend([int]$Seconds) {
  for ($i = 0; $i -lt $Seconds; $i++) {
    if (-not (Get-Process -Name "aba-backend" -ErrorAction SilentlyContinue)) { return $true }
    Start-Sleep -Seconds 1
  }
  return $false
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
  Write-Host "  desktop.log: $((Log-Lines 0 | Select-String 'remote debugging' | Select-Object -Last 1).Line)"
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

function Start-App([switch]$Cdp, [hashtable]$ExtraEnv = @{}, [int]$TimeoutS = 180, [switch]$ExpectFailure, [string]$Shortcut = "") {
  $exe = Get-AppExe
  if (-not $exe) { throw "installed app executable not found" }
  if ($Cdp) {
    $killed = Wait-NoWebView 30
    if ($killed -gt 0) { Write-Host "stopped $killed WebView2 process(es) left from an earlier start" }
  }
  $from = Log-Count
  $saved = @{}
  $envs = @{} + $ExtraEnv
  # remote debugging for the smoke test: the shell's QA switch (WebView2's own variable is not applied, see lib.rs)
  if ($Cdp) { $envs["ABA_WEBVIEW_REMOTE_DEBUGGING_PORT"] = "9222" }
  foreach ($k in $envs.Keys) { $saved[$k] = [Environment]::GetEnvironmentVariable($k); Set-Item "env:$k" $envs[$k] }
  try {
    if ($Shortcut) {                        # the way a user starts it: through the Start menu shortcut
      Start-Process -FilePath $Shortcut
      $proc = $null
      for ($i = 0; $i -lt 40 -and -not $proc; $i++) { Start-Sleep -Milliseconds 500; $proc = @(Get-AppProcess)[0] }
      if (-not $proc) { throw "the shortcut did not start the app" }
    } else { $proc = Start-Process -FilePath $exe.FullName -PassThru }
  }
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

# ---- background runs (Windows Task Scheduler)
$BackgroundTask = "AdmiralBet Analyst Background ($env:USERNAME)"
$BackgroundRuns = Join-Path $DataDir "background-runs.json"
function Get-BackgroundTask { Get-ScheduledTask -TaskName $BackgroundTask -ErrorAction SilentlyContinue }
function Get-BackgroundRun([int]$Index = 0) {
  if (-not (Test-Path $BackgroundRuns)) { return $null }
  try { return @(Get-Content $BackgroundRuns -Raw | ConvertFrom-Json)[$Index] } catch { return $null }
}
function Set-Setting([string]$Key, [string]$Json) { Db-Exec "INSERT OR REPLACE INTO settings(key, value_json) VALUES ('$Key', '$Json')" }
function Get-ToastHistory {
  # texts of this app's notifications in the Windows notification history (WinRT: Windows PowerShell 5.1 only)
  $code = "[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]; " +
    "[Windows.UI.Notifications.ToastNotificationManager]::History.GetHistory('$AppId') | " +
    "ForEach-Object { (`$_.Content.GetElementsByTagName('text') | ForEach-Object { `$_.InnerText }) -join ' | ' }"
  return @(& powershell.exe -NoProfile -EncodedCommand ([Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($code))))
}
