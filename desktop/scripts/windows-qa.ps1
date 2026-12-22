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
    7. background runs: the app creates its Task Scheduler entry when the setting is on; Windows starts a run while the
       app is closed; the app can be opened during a run;
    8. uninstall: program files, registry entry and Task Scheduler entry removed, user data kept, no process left;
    9. reinstall after uninstall: the kept database is picked up again; turning background runs off removes the entry.
  Evidence (JSON summary, desktop/backend logs, screenshots) goes to -OutDir.

  WARNING on a physical PC: this installs and uninstalls the app and writes a QA marker row into the app's
  database under %APPDATA%\com.admiralbetanalyst.desktop. Back up that folder first, or run it on a test account.
  For the WebView2 smoke test the app is started with ABA_WEBVIEW_REMOTE_DEBUGGING_PORT=9222 (remote debugging
  on 127.0.0.1 for that start only).

.EXAMPLE
  pwsh -File windows-qa.ps1 -Installer ".\AdmiralBet Analyst_0.5.0_x64-setup.exe" -ExpectedVersion 0.5.0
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
    # a settings row exists in every schema version; unknown keys are ignored by the app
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
  Assert "database migrated to the current schema" ([int]$schema -ge 11) "schema v$schema"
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

  # ------------------------------------------------------------------ 6. background runs (Task Scheduler)
  Assert "no Task Scheduler entry before the user turns background runs on" (-not (Get-BackgroundTask))
  # the setting is written into the database here; the user test clicks the button. No downloads in this test.
  [void](Set-Setting "automation.fixtures_hours" "0")
  [void](Set-Setting "automation.background" "true")
  $a = Start-App
  $t = $null
  for ($i = 0; $i -lt 30 -and -not $t; $i++) { Start-Sleep -Seconds 1; $t = Get-BackgroundTask }
  Assert "the app created its Task Scheduler entry" ([bool]$t) $BackgroundTask
  $c = Close-App $a
  [void](Wait-NoBackend 15)
  if ($t) {
    $act = $t.Actions[0]
    Assert "the entry has limited rights and needs a signed-in user" ("$($t.Principal.RunLevel)" -eq "Limited" -and "$($t.Principal.LogonType)" -eq "Interactive") "$($t.Principal.RunLevel), $($t.Principal.LogonType)"
    Assert "the entry starts the installed app" ($act.Execute.Trim('"') -eq (Get-AppExe).FullName -and $act.Arguments -like "--background-cycle*") "$($act.Execute) $($act.Arguments)"
    Remove-Item $BackgroundRuns -ErrorAction SilentlyContinue
    Start-ScheduledTask -TaskName $BackgroundTask
    for ($i = 0; $i -lt 180 -and -not (Get-BackgroundRun); $i++) { Start-Sleep -Seconds 1 }
    $r = Get-BackgroundRun
    if (-not $r) {                             # show where it is stuck: a stop request makes it write its threads
      Write-Host "----- diagnostics: background run without a result"
      Get-Process -Name "aba-backend", "admiralbet-analyst" -ErrorAction SilentlyContinue | Format-Table Id, Name, StartTime, CPU | Out-String | Write-Host
      Set-Content (Join-Path $DataDir "background.stop") "qa"
      Start-Sleep -Seconds 25
      Get-Content (Join-Path $DataDir "logs\background-stderr.log") -Tail 80 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "  $_" }
      Get-ChildItem (Join-Path $DataDir "logs") -Filter "*.jsonl" -ErrorAction SilentlyContinue | Select-Object -Last 1 | Get-Content -Tail 20 | ForEach-Object { Write-Host "  $_" }
    }
    $last = (Get-ScheduledTaskInfo -TaskName $BackgroundTask).LastTaskResult
    if (-not $r -and $last -eq 267011) {       # 0x41303: Windows has not run it (no interactive session on this machine)
      Record "Windows runs the entry while the app is closed" "NOT RUN" "this machine has no signed-in desktop session for the task; the same command is started directly instead"
      Start-Process -FilePath $act.Execute.Trim('"') -ArgumentList $act.Arguments -Wait
      $r = Get-BackgroundRun
    } else { Assert "Windows runs the entry while the app is closed" ([bool]$r) "last task result $last" }
    Assert "the background run finished its tasks" ($r.result -eq "finished") "$($r.result): $(($r.tasks | ForEach-Object { "$($_.task)=$($_.status)" }) -join ', ')"
    $bad = @($r.tasks | Where-Object { $_.status -in "failed", "timeout" })
    Assert "no task of the background run failed" ($bad.Count -eq 0) (($bad | ForEach-Object { "$($_.task): $($_.note)" }) -join "; ")
    Assert "nothing is left running after the background run" (Wait-NoBackend 20)
    # a notification that waits in the database is shown by the background run (the row is SIMULATED)
    $before = (Get-BackgroundRun).started
    $row = Db-Exec "INSERT INTO alerts(created_at, level, kind, title, message) VALUES (strftime('%Y-%m-%dT%H:%M:%S+00:00','now'), 'warning', 'provider', 'QA background notice', 'SIMULATED by the installer QA')"
    Start-ScheduledTask -TaskName $BackgroundTask
    for ($i = 0; $i -lt 120 -and (Get-BackgroundRun).started -eq $before; $i++) { Start-Sleep -Seconds 1 }
    [void](Wait-NoBackend 20)
    Start-Sleep -Seconds 5
    $h = Get-ToastHistory
    Assert "Windows received a notification from a background run (notification history)" ($row -and @($h | Where-Object { $_ -like "*QA background notice*" }).Count -gt 0) (($h | Select-Object -First 3) -join " ## ")
    # the app is opened while a run is starting or working: it must come up, and only one of them may own the data
    Start-ScheduledTask -TaskName $BackgroundTask
    Start-Sleep -Seconds 3
    $a = Start-App
    Assert "the app opens while a background run is active" $a.Healthy "port $($a.Port); run: $((Get-BackgroundRun).result)"
    # a run started while the app is open leaves at once
    $n = (Get-Content $BackgroundRuns -Raw -ErrorAction SilentlyContinue)
    $p = Start-Process -FilePath $act.Execute.Trim('"') -ArgumentList $act.Arguments -PassThru
    $ended = $p.WaitForExit(60000)
    Assert "a background run does nothing while the app is open" ($ended -and $n -and (Get-Content $BackgroundRuns -Raw) -eq $n)
    $c = Close-App $a
    Assert "app closes after the overlap test" ($c.Exited -and (Wait-NoBackend 20)) $c.How
  }

  # ------------------------------------------------------------------ 7. uninstall
  $dir = Get-InstallDir
  $un = (Get-UninstallEntry).UninstallString -replace '"', ''
  Start-Process -FilePath $un -ArgumentList "/S" -Wait
  $gone = Wait-Uninstalled $dir 120
  Assert "uninstall removes the program and its registry entry (uninstaller finished)" $gone $dir
  Assert "uninstall keeps the user's data (database)" (Test-Path $DbFile) $DbFile
  Assert "uninstall removes the Task Scheduler entry" (-not (Get-BackgroundTask))
  Assert "no app or backend process after uninstall" ((Wait-NoBackend 5) -and -not (Get-Process | Where-Object { $_.Path -like "$dir*" }))

  # ------------------------------------------------------------------ 8. reinstall picks the data up again
  $rc = Install $Installer
  $a = Start-App
  Assert "reinstall starts healthy" $a.Healthy
  if ($upgradeTested) {
    $n = Db-Query "SELECT COUNT(*) FROM settings WHERE key='qa.upgrade-marker'"
    Assert "reinstall uses the kept database" ($n -eq "1") "markers: $n"
  }
  for ($i = 0; $i -lt 30 -and -not (Get-BackgroundTask); $i++) { Start-Sleep -Seconds 1 }
  Assert "the Task Scheduler entry comes back with the kept setting" ([bool](Get-BackgroundTask))
  $c = Close-App $a
  Assert "close after the reinstall is clean" ($c.Exited -and (Wait-NoBackend 15)) $c.How
  [void](Set-Setting "automation.background" "false")
  $a = Start-App
  for ($i = 0; $i -lt 30 -and (Get-BackgroundTask); $i++) { Start-Sleep -Seconds 1 }
  Assert "turning background runs off removes the entry" (-not (Get-BackgroundTask))
  $c = Close-App $a
  Assert "final close clean" ($c.Exited -and (Wait-NoBackend 15)) $c.How
}
catch {
  Record "QA script" "FAIL" $_.Exception.Message
}
finally {
  if (Get-BackgroundTask) { Unregister-ScheduledTask -TaskName $BackgroundTask -Confirm:$false -ErrorAction SilentlyContinue }
  if (Test-Path $BackgroundRuns) { Copy-Item -Force $BackgroundRuns $OutDir }
  Get-Process -Name "aba-backend" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
  if (Test-Path (Join-Path $DataDir "logs")) { Copy-Item -Recurse -Force (Join-Path $DataDir "logs") (Join-Path $OutDir "app-logs") }
  $Results | ConvertTo-Json -Depth 4 | Set-Content (Join-Path $OutDir "windows-qa.json") -Encoding utf8
  $Results | Format-Table -AutoSize | Out-String -Width 220 | Write-Host
}
$failed = @($Results | Where-Object { $_.status -eq "FAIL" })
if ($failed.Count -gt 0) { Write-Host "$($failed.Count) check(s) FAILED"; exit 1 }
Write-Host "all executed checks passed ($(@($Results | Where-Object { $_.status -eq 'NOT RUN' }).Count) not run)"
exit 0
