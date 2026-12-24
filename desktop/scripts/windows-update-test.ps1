<#
.SYNOPSIS
  Real update of the installed app on Windows: find the new version, refuse wrong files, install after a click, start again.

.DESCRIPTION
  -OldInstaller is a TEST build of the same code with an older version number. It differs from the product in its settings
  only: it looks for updates at http://127.0.0.1:8799 and trusts a key made for this one test run. The product has no switch
  for that. The new version is the product installer that will be released, signed for this test with the test key.
  -Www holds that installer, latest.json (correct) and latest-other-key.json (the same file signed with an unknown key).

  Checked: no server -> the app works and says so; the same and an older version are not offered; an unknown key, a changed
  file and a signature for another version are refused and nothing changes; the update waits for a running job and can be
  cancelled; then the app makes a backup, closes, installs, opens again with the user's data; no process and no used
  installer stays behind.

  Installs the app and writes test rows into its database: for a disposable machine only.
#>
param(
  [Parameter(Mandatory = $true)] [string]$OldInstaller,
  [Parameter(Mandatory = $true)] [string]$OldVersion,
  [Parameter(Mandatory = $true)] [string]$NewVersion,
  [Parameter(Mandatory = $true)] [string]$Www,
  [Parameter(Mandatory = $true)] [string]$NodeModules,
  [string]$OutDir = "update-evidence",
  [Parameter(Mandatory = $true)] [switch]$DisposableMachine
)
$ErrorActionPreference = "Stop"
$AppId = "com.admiralbetanalyst.desktop"
$DataDir = Join-Path $env:APPDATA $AppId
$LogFile = Join-Path $DataDir "logs\desktop.log"
$DbFile = Join-Path $DataDir "analyst.sqlite3"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$OutDir = (Resolve-Path $OutDir).Path
$Www = (Resolve-Path $Www).Path
$Results = [System.Collections.Generic.List[object]]::new()
. (Join-Path $PSScriptRoot "windows-qa-lib.ps1")
$env:NODE_PATH = $NodeModules
$Server = $null
$Step = 0

function Walk([string]$Check, [string]$Action, [string]$Want, [string]$Text = "") {
  $script:Step++
  $o = & node (Join-Path $PSScriptRoot "update-walk.cjs") $OutDir ("{0:d2}-{1}" -f $script:Step, $Action) $Action $Want $Text | Select-Object -Last 1
  Assert $Check ($LASTEXITCODE -eq 0) "$o"
}
function Offer([scriptblock]$Change, [string]$From = "latest-good.json") {
  $j = Get-Content (Join-Path $Www $From) -Raw | ConvertFrom-Json
  & $Change $j
  $j | ConvertTo-Json -Depth 6 | Set-Content (Join-Path $Www "latest.json") -Encoding utf8NoBOM
}
function Pre-Update-Backups {
  @(Get-ChildItem (Join-Path $DataDir "backups") -Filter "*.json" -ErrorAction SilentlyContinue |
    ForEach-Object { Get-Content $_.FullName -Raw | ConvertFrom-Json } | Where-Object { $_.reason -eq "pre-update" })
}
function Used-Installers { @(Get-ChildItem $env:TEMP -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -like "*-updater-*" }) }
function Unchanged([string]$After) {
  $v = (Get-UninstallEntry).DisplayVersion
  $alive = $false
  try { $alive = (Invoke-RestMethod "http://127.0.0.1:$($a.Port)/api/health").ok } catch {}
  Assert "nothing changed after $After" ($v -eq $OldVersion -and $alive -and (Pre-Update-Backups).Count -eq 0 -and (Used-Installers).Count -eq 0) "version $v, engine works: $alive"
}

try {
  Copy-Item (Join-Path $Www "latest.json") (Join-Path $Www "latest-good.json")
  $file = Get-ChildItem $Www -Filter "*.exe" | Select-Object -First 1
  $rc = Install $OldInstaller
  Assert "older version installed" ($rc -eq 0 -and (Get-UninstallEntry).DisplayVersion -eq $OldVersion) "version $((Get-UninstallEntry).DisplayVersion)"
  $a = Start-App -Cdp
  Assert "older version starts" $a.Healthy "port $($a.Port)"
  if (-not $a.Healthy) { throw "the older version did not start" }
  [void](Db-Exec "INSERT OR REPLACE INTO settings(key, value_json) VALUES ('qa.update-marker', '1')")

  Walk "without a server the app works and says that the check failed" "check" "unreachable" "The check did not work"

  $Server = Start-Process python -ArgumentList "-m", "http.server", "8799", "--bind", "127.0.0.1", "--directory", "`"$Www`"" -PassThru -WindowStyle Hidden
  for ($i = 0; $i -lt 30; $i++) { try { [void](Invoke-WebRequest "http://127.0.0.1:8799/latest.json" -UseBasicParsing); break } catch { Start-Sleep -Seconds 1 } }

  Offer { param($j) $j.version = $OldVersion }
  Walk "the same version is not offered" "check" "current" "You have the latest version"
  Offer { param($j) $j.version = "0.4.0" }
  Walk "an older version is not offered" "check" "current" "You have the latest version"

  # ---- files that must be refused
  Offer { param($j) } "latest-other-key.json"
  Walk "offered: a file signed with an unknown key" "check" "available"
  Walk "a file signed with an unknown key is refused" "install" "failed" "refused"
  Unchanged "the unknown key"

  $bytes = [IO.File]::ReadAllBytes($file.FullName)
  $at = [int]($bytes.Length / 2)
  $bytes[$at] = $bytes[$at] -bxor 1
  [IO.File]::WriteAllBytes((Join-Path $Www "changed.exe"), $bytes)
  Offer { param($j) $j.platforms."windows-x86_64".url = "http://127.0.0.1:8799/changed.exe" }
  Walk "offered: a changed file" "check" "available"
  Walk "a changed file is refused" "install" "failed" "refused"
  Unchanged "the changed file"

  Offer { param($j) $j.version = "9.0.0" }
  Walk "offered: a file signed for another version" "check" "available"
  Walk "a signature for another version is refused" "install" "failed" "refused"
  Unchanged "the signature for another version"

  # ---- the update waits for a running job
  Offer { param($j) }
  Walk "the new version is offered" "check" "available" "Version $NewVersion is available"
  [void](Db-Exec "INSERT INTO jobs(id, kind, status, created_at) VALUES ('qa-update', 'qa-update', 'running', strftime('%Y-%m-%dT%H:%M:%S+00:00','now'))")
  Walk "the update waits while a job is running" "install" "waiting" "qa-update"
  Walk "waiting can be cancelled" "cancel" "available"
  Start-Sleep -Seconds 8
  Unchanged "the cancelled update"
  Walk "started again, it waits again" "install" "waiting" "qa-update"

  # ---- the update
  $from = Log-Count
  $old = $a.Proc
  [void](Db-Exec "UPDATE jobs SET status='done' WHERE id='qa-update'")
  Walk "when the job is done the app closes to install the new version" "state" "installing|closed"
  Assert "the old program ended" ($old.WaitForExit(60000))
  $again = $null
  for ($i = 0; $i -lt 300 -and -not $again; $i++) {
    Start-Sleep -Seconds 1
    if ((Get-UninstallEntry).DisplayVersion -eq $NewVersion -and (Log-Lines $from | Select-String "backend healthy" -Quiet)) { $again = @(Get-AppProcess)[0] }
  }
  Assert "Windows shows the new version" ((Get-UninstallEntry).DisplayVersion -eq $NewVersion) "DisplayVersion $((Get-UninstallEntry).DisplayVersion)"
  Assert "the app opened again by itself and its engine works" ([bool]$again)
  Assert "one app and one engine are running" (@(Get-AppProcess).Count -eq 1 -and @(Get-Process -Name "aba-backend" -ErrorAction SilentlyContinue).Count -ge 1) "apps $(@(Get-AppProcess).Count)"
  $b = @(Pre-Update-Backups)
  $good = $false
  if ($b.Count -eq 1) { $good = (Get-FileHash (Join-Path $DataDir "backups\$($b[0].name)") -Algorithm SHA256).Hash.ToLower() -eq $b[0].sha256 }
  Assert "a backup was made before the update and its checksum is right" $good "$($b.name)"
  Assert "the user's data is still there" ((Db-Query "SELECT COUNT(*) FROM settings WHERE key='qa.update-marker'") -eq "1")
  Log-Lines $from | Select-Object -Last 30 | ForEach-Object { Write-Host "  $_" }
  if ($again) {
    $c = Close-App ([pscustomobject]@{ Proc = $again })
    Assert "the new version closes cleanly" ($c.Exited -and (Wait-NoBackend 20)) $c.How
  }

  # ---- the product after the update: it reads the real address with the real key
  $a = Start-App -Cdp
  Assert "the new version starts normally" $a.Healthy "port $($a.Port)"
  Walk "the new version checks the project's public releases (no release yet, or the latest one)" "check" "unreachable|current|available"
  Assert "the used installer is removed" ((Used-Installers).Count -eq 0) ((Used-Installers).Name -join ", ")
  $c = Close-App $a
  Assert "final close clean" ($c.Exited -and (Wait-NoBackend 20)) $c.How
}
catch {
  Record "update test script" "FAIL" "$($_.Exception.Message) $($_.InvocationInfo.PositionMessage)"
  Show-Diagnostics "update test" 0
}
finally {
  if ($Server) { Stop-Process -Id $Server.Id -Force -ErrorAction SilentlyContinue }
  Get-Process -Name "aba-backend" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
  if (Test-Path (Join-Path $DataDir "logs")) { Copy-Item -Recurse -Force (Join-Path $DataDir "logs") (Join-Path $OutDir "app-logs") }
  $Results | ConvertTo-Json -Depth 4 | Set-Content (Join-Path $OutDir "windows-update-test.json") -Encoding utf8
}
$failed = @($Results | Where-Object { $_.status -eq "FAIL" })
Write-Host "$(@($Results | Where-Object { $_.status -eq 'PASS' }).Count) passed, $($failed.Count) failed"
if ($failed.Count -gt 0) { exit 1 }
exit 0
